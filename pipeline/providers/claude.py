"""
Provider Anthropic Claude (REST direct) :
- Temps réel : POST /v1/messages avec Prompt Caching (`cache_control: ephemeral`) et JSON Schema strict
- Batch API  : POST /v1/messages/batches (-50% cumulable avec Prompt Caching)
"""
from __future__ import annotations
import json
import os
import time
from typing import Any

import requests

from ..config import ModelSpec
from ..prompting import JSON_SCHEMA_V2
from .base import BaseProvider, BatchItem, BatchJobInfo, LLMResponse, extract_json

ANTHROPIC_BASE = "https://api.anthropic.com/v1"
ANTHROPIC_VERSION = "2023-06-01"


class ClaudeProvider(BaseProvider):
    def __init__(self, spec: ModelSpec, api_key: str | None = None):
        super().__init__(spec)
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY manquante. Ajoutez-la dans .env ou vos variables d'environnement."
            )
        return {
            "x-api-key": self.api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

    def build_message_params(
        self,
        item: BatchItem,
        *,
        temperature: float | None = None,
        max_tokens: int = 1200,
        effort: str | None = "low",
        use_structured_output: bool = True,
        json_schema: dict | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.spec.model_id,
            "max_tokens": max_tokens,
            "system": [
                {
                    "type": "text",
                    "text": item.system_prompt,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [
                {
                    "role": "user",
                    "content": item.user_prompt,
                }
            ],
        }
        if temperature is not None:
            params["temperature"] = temperature
        out_cfg: dict[str, Any] = {}
        if effort is not None:
            out_cfg["effort"] = effort
        if use_structured_output:
            out_cfg["format"] = {
                "type": "json_schema",
                "schema": json_schema if json_schema is not None else JSON_SCHEMA_V2,
            }
        if out_cfg:
            params["output_config"] = out_cfg
        return params

    def _parse_message_body(
        self, custom_id: str, data: dict[str, Any], *, is_batch: bool, latency_s: float
    ) -> LLMResponse:
        blocks = data.get("content", [])
        text_parts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
        raw = "\n".join(text_parts).strip()
        usage = data.get("usage", {}) or {}
        tok_in = int(usage.get("input_tokens", 0))
        tok_out = int(usage.get("output_tokens", 0))
        cache_read = int(usage.get("cache_read_input_tokens", 0))
        cache_write = int(usage.get("cache_creation_input_tokens", 0))
        cost = self.spec.compute_cost(
            tokens_in=tok_in,
            tokens_out=tok_out,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            is_batch=is_batch,
        )
        return LLMResponse(
            ok=True,
            custom_id=custom_id,
            model_used=data.get("model", self.spec.model_id),
            raw_content=raw,
            parsed=extract_json(raw),
            tokens_in=tok_in,
            tokens_out=tok_out,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            cost_usd=cost,
            latency_s=latency_s,
        )

    def call_realtime(
        self,
        item: BatchItem,
        *,
        temperature: float | None = None,
        max_tokens: int = 1200,
        timeout: float = 90.0,
        json_schema: dict | None = None,
    ) -> LLMResponse:
        use_schema = True
        temp = temperature
        for attempt in range(4):
            payload = self.build_message_params(
                item,
                temperature=temp,
                max_tokens=max_tokens,
                use_structured_output=use_schema,
                json_schema=json_schema,
            )
            t0 = time.time()
            try:
                r = requests.post(
                    f"{ANTHROPIC_BASE}/messages",
                    headers=self._headers(),
                    json=payload,
                    timeout=timeout,
                )
            except Exception as e:
                if attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                return LLMResponse(False, item.custom_id, self.spec.model_id, "", None, 0, 0, latency_s=time.time() - t0, error=f"network: {e}")

            dt = time.time() - t0
            if r.status_code == 200:
                return self._parse_message_body(item.custom_id, r.json(), is_batch=False, latency_s=dt)

            # Fallbacks automatiques sur paramètres spécifiques aux versions de modèles
            if r.status_code == 400 and temp is not None and "temperature" in r.text:
                temp = None
                continue
            if r.status_code == 400 and use_schema and "output_config" in r.text:
                use_schema = False
                continue

            if r.status_code in (429, 500, 502, 503, 529) and attempt < 3:
                retry_after = float(r.headers.get("retry-after", 2 ** (attempt + 1)))
                time.sleep(min(retry_after, 30.0))
                continue

            return LLMResponse(
                False,
                item.custom_id,
                self.spec.model_id,
                "",
                None,
                0,
                0,
                latency_s=dt,
                error=f"HTTP {r.status_code}: {r.text[:400]}",
            )
        return LLMResponse(False, item.custom_id, self.spec.model_id, "", None, 0, 0, error="max retries exceeded")

    def submit_batch(
        self,
        items: list[BatchItem],
        *,
        display_name: str,
        temperature: float | None = None,
        max_tokens: int = 1200,
        effort: str | None = "low",
    ) -> BatchJobInfo:
        if not items:
            raise ValueError("Impossible de soumettre un batch vide.")
        reqs = [
            {
                "custom_id": it.custom_id,
                "params": self.build_message_params(
                    it, temperature=temperature, max_tokens=max_tokens, effort=effort, use_structured_output=True
                ),
            }
            for it in items
        ]
        r = requests.post(
            f"{ANTHROPIC_BASE}/messages/batches",
            headers=self._headers(),
            json={"requests": reqs},
            timeout=180.0,
        )
        # Fallback si output_config ou temperature rejeté en batch
        if r.status_code == 400 and ("output_config" in r.text or "temperature" in r.text):
            for req in reqs:
                if "output_config" in r.text:
                    req["params"].pop("output_config", None)
                if "temperature" in r.text:
                    req["params"].pop("temperature", None)
            r = requests.post(
                f"{ANTHROPIC_BASE}/messages/batches",
                headers=self._headers(),
                json={"requests": reqs},
                timeout=180.0,
            )
        if r.status_code not in (200, 201):
            raise RuntimeError(f"Échec soumission batch Claude (HTTP {r.status_code}): {r.text[:500]}")
        data = r.json()
        return self._to_batch_info(data, fallback_total=len(items))

    def _to_batch_info(self, data: dict[str, Any], fallback_total: int = 0) -> BatchJobInfo:
        counts = data.get("request_counts", {}) or {}
        succeeded = int(counts.get("succeeded", 0))
        errored = int(counts.get("errored", 0)) + int(counts.get("expired", 0)) + int(counts.get("canceled", 0))
        processing = int(counts.get("processing", 0))
        total = succeeded + errored + processing or fallback_total
        proc_status = data.get("processing_status", "in_progress")
        status = "ended" if proc_status == "ended" else proc_status
        return BatchJobInfo(
            external_batch_id=data["id"],
            provider="claude",
            model_id=self.spec.model_id,
            status=status,
            total=total,
            succeeded=succeeded,
            errored=errored,
            results_uri=data.get("results_url"),
            raw_meta=data,
        )

    def get_batch_status(self, external_batch_id: str) -> BatchJobInfo:
        r = requests.get(
            f"{ANTHROPIC_BASE}/messages/batches/{external_batch_id}",
            headers=self._headers(),
            timeout=60.0,
        )
        if r.status_code != 200:
            raise RuntimeError(f"Erreur statut batch Claude (HTTP {r.status_code}): {r.text[:400]}")
        return self._to_batch_info(r.json())

    def collect_batch_results(self, external_batch_id: str) -> list[LLMResponse]:
        info = self.get_batch_status(external_batch_id)
        if info.status != "ended":
            raise RuntimeError(f"Le batch {external_batch_id} n'est pas terminé (status={info.status}).")
        url = info.results_uri or f"{ANTHROPIC_BASE}/messages/batches/{external_batch_id}/results"
        r = requests.get(url, headers=self._headers(), timeout=300.0)
        if r.status_code != 200:
            raise RuntimeError(f"Erreur téléchargement résultats batch Claude (HTTP {r.status_code}): {r.text[:400]}")
        return self.parse_batch_jsonl(r.text)

    def parse_batch_jsonl(self, jsonl_text: str) -> list[LLMResponse]:
        """Parse le JSONL renvoyé par `/v1/messages/batches/{id}/results`."""
        out: list[LLMResponse] = []
        for line in jsonl_text.splitlines():
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            cid = entry.get("custom_id", "")
            res = entry.get("result", {}) or {}
            rtype = res.get("type")
            if rtype == "succeeded" and isinstance(res.get("message"), dict):
                out.append(self._parse_message_body(cid, res["message"], is_batch=True, latency_s=0.0))
            else:
                err_obj = res.get("error") or rtype or "batch_item_failed"
                out.append(
                    LLMResponse(
                        ok=False,
                        custom_id=cid,
                        model_used=self.spec.model_id,
                        raw_content="",
                        parsed=None,
                        tokens_in=0,
                        tokens_out=0,
                        error=str(err_obj),
                    )
                )
        return out
