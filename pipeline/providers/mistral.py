"""
Provider Mistral AI (REST direct, aucune dépendance SDK lourde) :
- Temps réel : POST /v1/chat/completions avec `response_format: json_schema` strict + cache implicite
- Batch API  : POST /v1/files (purpose=batch) + POST /v1/batch/jobs (-50% cumulable avec cache)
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

MISTRAL_BASE = "https://api.mistral.ai/v1"


class MistralProvider(BaseProvider):
    def __init__(self, spec: ModelSpec, api_key: str | None = None):
        super().__init__(spec)
        self.api_key = api_key or os.environ.get("MISTRAL_API_KEY", "")

    def _headers(self, json_content: bool = True) -> dict[str, str]:
        if not self.api_key:
            raise RuntimeError(
                "MISTRAL_API_KEY manquante. Ajoutez-la dans .env ou vos variables d'environnement."
            )
        h = {"Authorization": f"Bearer {self.api_key}"}
        if json_content:
            h["Content-Type"] = "application/json"
        return h

    def build_chat_body(
        self,
        item: BatchItem,
        *,
        temperature: float = 0.1,
        max_tokens: int = 10000,
        reasoning_effort: str | None = "low",
        use_json_schema: bool = True,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.spec.model_id,
            "messages": [
                {"role": "system", "content": item.system_prompt},
                {"role": "user", "content": item.user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if reasoning_effort is not None and "large-4" in self.spec.model_id:
            body["reasoning_effort"] = reasoning_effort
        if use_json_schema:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "classification_milei_v3",
                    "strict": True,
                    "schema": JSON_SCHEMA_V2,
                },
            }
        else:
            body["response_format"] = {"type": "json_object"}
        return body

    def _parse_chat_body(
        self, custom_id: str, data: dict[str, Any], *, is_batch: bool, latency_s: float
    ) -> LLMResponse:
        choices = data.get("choices") or []
        raw = ""
        if choices:
            msg = choices[0].get("message") or {}
            content = msg.get("content")
            if isinstance(content, str):
                raw = content.strip()
            elif isinstance(content, list):
                raw = "\n".join(
                    p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"
                ).strip()

        usage = data.get("usage") or {}
        prompt_total = int(usage.get("prompt_tokens", 0))
        cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0))
        non_cached_in = max(0, prompt_total - cached)
        tok_out = int(usage.get("completion_tokens", 0))
        cost = self.spec.compute_cost(
            tokens_in=non_cached_in,
            tokens_out=tok_out,
            cache_read_tokens=cached,
            cache_write_tokens=0,
            is_batch=is_batch,
        )
        return LLMResponse(
            ok=bool(raw),
            custom_id=custom_id,
            model_used=data.get("model", self.spec.model_id),
            raw_content=raw,
            parsed=extract_json(raw),
            tokens_in=non_cached_in,
            tokens_out=tok_out,
            cache_read_tokens=cached,
            cache_write_tokens=0,
            cost_usd=cost,
            latency_s=latency_s,
            error=None if raw else "réponse Mistral vide",
        )

    def call_realtime(
        self,
        item: BatchItem,
        *,
        temperature: float = 0.1,
        max_tokens: int = 10000,
        timeout: float = 150.0,
    ) -> LLMResponse:
        use_schema = True
        for attempt in range(4):
            body = self.build_chat_body(
                item, temperature=temperature, max_tokens=max_tokens, use_json_schema=use_schema
            )
            t0 = time.time()
            try:
                r = requests.post(
                    f"{MISTRAL_BASE}/chat/completions",
                    headers=self._headers(),
                    json=body,
                    timeout=timeout,
                )
            except Exception as e:
                if attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                return LLMResponse(
                    False, item.custom_id, self.spec.model_id, "", None, 0, 0,
                    latency_s=time.time() - t0, error=f"network: {e}"
                )

            dt = time.time() - t0
            if r.status_code == 200:
                return self._parse_chat_body(item.custom_id, r.json(), is_batch=False, latency_s=dt)

            if r.status_code in (400, 422) and use_schema and "json_schema" in r.text:
                use_schema = False
                continue

            if r.status_code in (429, 500, 502, 503, 504, 520, 522, 524) and attempt < 3:
                retry_after = float(r.headers.get("retry-after", 2 ** (attempt + 1)))
                time.sleep(min(retry_after, 30.0))
                continue

            return LLMResponse(
                False, item.custom_id, self.spec.model_id, "", None, 0, 0,
                latency_s=dt, error=f"HTTP {r.status_code}: {r.text[:400]}"
            )
        return LLMResponse(False, item.custom_id, self.spec.model_id, "", None, 0, 0, error="max retries exceeded")

    def submit_batch(
        self,
        items: list[BatchItem],
        *,
        display_name: str,
        temperature: float = 0.1,
        max_tokens: int = 10000,
    ) -> BatchJobInfo:
        if not items:
            raise ValueError("Impossible de soumettre un batch vide.")
        lines = []
        for it in items:
            body = self.build_chat_body(
                it, temperature=temperature, max_tokens=max_tokens, use_json_schema=True
            )
            lines.append(json.dumps({"custom_id": it.custom_id, "body": body}, ensure_ascii=False))
        jsonl_bytes = ("\n".join(lines) + "\n").encode("utf-8")

        # 1. Upload JSONL via /v1/files
        r_up = requests.post(
            f"{MISTRAL_BASE}/files",
            headers=self._headers(json_content=False),
            data={"purpose": "batch"},
            files={"file": (f"{display_name}.jsonl", jsonl_bytes, "application/jsonl")},
            timeout=180.0,
        )
        if r_up.status_code not in (200, 201):
            raise RuntimeError(f"Échec upload JSONL Mistral (HTTP {r_up.status_code}): {r_up.text[:400]}")
        file_id = r_up.json()["id"]

        # 2. Créer le Batch Job
        r_job = requests.post(
            f"{MISTRAL_BASE}/batch/jobs",
            headers=self._headers(),
            json={
                "input_files": [file_id],
                "model": self.spec.model_id,
                "endpoint": "/v1/chat/completions",
                "metadata": {"display_name": display_name},
                "timeout_hours": 24,
            },
            timeout=120.0,
        )
        if r_job.status_code not in (200, 201):
            raise RuntimeError(f"Échec création batch Mistral (HTTP {r_job.status_code}): {r_job.text[:400]}")
        return self._to_batch_info(r_job.json(), fallback_total=len(items))

    def _to_batch_info(self, data: dict[str, Any], fallback_total: int = 0) -> BatchJobInfo:
        raw_status = str(data.get("status", "QUEUED")).upper()
        if raw_status == "SUCCESS":
            status = "ended"
        elif raw_status in ("FAILED", "TIMEOUT_EXCEEDED"):
            status = "failed"
        elif raw_status in ("CANCELLED", "CANCELLATION_REQUESTED"):
            status = "canceled"
        else:
            status = "in_progress"

        total = int(data.get("total_requests") or fallback_total)
        succeeded = int(data.get("succeeded_requests") or 0)
        errored = int(data.get("failed_requests") or 0)
        return BatchJobInfo(
            external_batch_id=data["id"],
            provider="mistral",
            model_id=self.spec.model_id,
            status=status,
            total=total,
            succeeded=succeeded,
            errored=errored,
            results_uri=data.get("output_file"),
            raw_meta=data,
        )

    def get_batch_status(self, external_batch_id: str) -> BatchJobInfo:
        r = requests.get(
            f"{MISTRAL_BASE}/batch/jobs/{external_batch_id}",
            headers=self._headers(json_content=False),
            timeout=60.0,
        )
        if r.status_code != 200:
            raise RuntimeError(f"Erreur statut batch Mistral (HTTP {r.status_code}): {r.text[:400]}")
        return self._to_batch_info(r.json())

    def collect_batch_results(self, external_batch_id: str) -> list[LLMResponse]:
        info = self.get_batch_status(external_batch_id)
        if info.status != "ended":
            raise RuntimeError(f"Le batch Mistral {external_batch_id} n'est pas terminé (status={info.status}).")
        if not info.results_uri:
            raise RuntimeError(f"Aucun output_file trouvé pour le batch Mistral {external_batch_id}.")
        r = requests.get(
            f"{MISTRAL_BASE}/files/{info.results_uri}/content",
            headers=self._headers(json_content=False),
            timeout=300.0,
        )
        if r.status_code != 200:
            raise RuntimeError(f"Erreur téléchargement résultats Mistral (HTTP {r.status_code}): {r.text[:400]}")
        return self.parse_batch_jsonl(r.text)

    def parse_batch_jsonl(self, jsonl_text: str) -> list[LLMResponse]:
        out: list[LLMResponse] = []
        for line in jsonl_text.splitlines():
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            cid = entry.get("custom_id", "")
            resp = entry.get("response") or {}
            status_code = int(resp.get("status_code", 0))
            body = resp.get("body")
            if status_code == 200 and isinstance(body, dict):
                out.append(self._parse_chat_body(cid, body, is_batch=True, latency_s=0.0))
            else:
                err = entry.get("error") or resp.get("body") or f"HTTP {status_code}"
                out.append(
                    LLMResponse(False, cid, self.spec.model_id, "", None, 0, 0, error=str(err)[:400])
                )
        return out
