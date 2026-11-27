"""
Provider Google Gemini (REST direct, aucune dépendance SDK lourde) :
- Temps réel : POST /v1beta/models/{model}:generateContent (responseSchema strict + cache implicite)
- Batch API  : POST /v1beta/models/{model}:batchGenerateContent (-50%, inline ou upload JSONL Files API)
"""
from __future__ import annotations
import json
import os
import time
from typing import Any

import requests

from ..config import ModelSpec
from ..prompting import gemini_response_schema
from .base import BaseProvider, BatchItem, BatchJobInfo, LLMResponse, extract_json

GEMINI_BASE = "https://generativelanguage.googleapis.com"


class GeminiProvider(BaseProvider):
    def __init__(self, spec: ModelSpec, api_key: str | None = None):
        super().__init__(spec)
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")

    def _headers(self, content_type: str = "application/json") -> dict[str, str]:
        if not self.api_key:
            raise RuntimeError(
                "GEMINI_API_KEY manquante. Créez-en une sur https://aistudio.google.com/apikey et ajoutez-la dans .env."
            )
        return {
            "x-goog-api-key": self.api_key,
            "Content-Type": content_type,
        }

    def build_generate_request(
        self,
        item: BatchItem,
        *,
        temperature: float = 0.1,
        max_tokens: int = 750,
    ) -> dict[str, Any]:
        return {
            "systemInstruction": {
                "parts": [{"text": item.system_prompt}],
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": item.user_prompt}],
                }
            ],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
                "responseMimeType": "application/json",
                "responseSchema": gemini_response_schema(),
            },
        }

    def _parse_generate_response(
        self, custom_id: str, data: dict[str, Any], *, is_batch: bool, latency_s: float
    ) -> LLMResponse:
        candidates = data.get("candidates", [])
        raw = ""
        if candidates:
            parts = (candidates[0].get("content") or {}).get("parts", [])
            raw = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p).strip()

        usage = data.get("usageMetadata", {}) or {}
        prompt_total = int(usage.get("promptTokenCount", 0))
        cached = int(usage.get("cachedContentTokenCount", 0))
        non_cached_in = max(0, prompt_total - cached)
        # Sur Gemini, candidatesTokenCount + thoughtsTokenCount sont facturés au tarif output
        out_tok = int(usage.get("candidatesTokenCount", 0)) + int(usage.get("thoughtsTokenCount", 0))
        cost = self.spec.compute_cost(
            tokens_in=non_cached_in,
            tokens_out=out_tok,
            cache_read_tokens=cached,
            cache_write_tokens=0,
            is_batch=is_batch,
        )
        return LLMResponse(
            ok=bool(raw),
            custom_id=custom_id,
            model_used=self.spec.model_id,
            raw_content=raw,
            parsed=extract_json(raw),
            tokens_in=non_cached_in,
            tokens_out=out_tok,
            cache_read_tokens=cached,
            cache_write_tokens=0,
            cost_usd=cost,
            latency_s=latency_s,
            error=None if raw else "réponse Gemini vide",
        )

    def call_realtime(
        self,
        item: BatchItem,
        *,
        temperature: float = 0.1,
        max_tokens: int = 750,
        timeout: float = 90.0,
    ) -> LLMResponse:
        url = f"{GEMINI_BASE}/v1beta/models/{self.spec.model_id}:generateContent"
        payload = self.build_generate_request(item, temperature=temperature, max_tokens=max_tokens)
        for attempt in range(4):
            t0 = time.time()
            try:
                r = requests.post(url, headers=self._headers(), json=payload, timeout=timeout)
            except Exception as e:
                if attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                return LLMResponse(False, item.custom_id, self.spec.model_id, "", None, 0, 0, latency_s=time.time() - t0, error=f"network: {e}")

            dt = time.time() - t0
            if r.status_code == 200:
                return self._parse_generate_response(item.custom_id, r.json(), is_batch=False, latency_s=dt)
            if r.status_code in (429, 500, 502, 503) and attempt < 3:
                time.sleep(min(2 ** (attempt + 1), 30.0))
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

    def _upload_jsonl_file(self, jsonl_bytes: bytes, display_name: str) -> str:
        """Upload d'un fichier JSONL via la Gemini Files API (resumable upload)."""
        start_headers = {
            "x-goog-api-key": self.api_key,
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(len(jsonl_bytes)),
            "X-Goog-Upload-Header-Content-Type": "application/jsonl",
            "Content-Type": "application/json",
        }
        r1 = requests.post(
            f"{GEMINI_BASE}/upload/v1beta/files",
            headers=start_headers,
            json={"file": {"display_name": display_name}},
            timeout=60.0,
        )
        if r1.status_code not in (200, 201):
            raise RuntimeError(f"Échec init upload Gemini Files API (HTTP {r1.status_code}): {r1.text[:400]}")
        upload_url = r1.headers.get("X-Goog-Upload-URL") or r1.headers.get("x-goog-upload-url")
        if not upload_url:
            raise RuntimeError("Header X-Goog-Upload-URL absent de la réponse Gemini.")

        up_headers = {
            "Content-Length": str(len(jsonl_bytes)),
            "X-Goog-Upload-Offset": "0",
            "X-Goog-Upload-Command": "upload, finalize",
        }
        r2 = requests.post(upload_url, headers=up_headers, data=jsonl_bytes, timeout=300.0)
        if r2.status_code not in (200, 201):
            raise RuntimeError(f"Échec upload JSONL Gemini (HTTP {r2.status_code}): {r2.text[:400]}")
        info = r2.json()
        return info["file"]["name"]

    def submit_batch(
        self,
        items: list[BatchItem],
        *,
        display_name: str,
        temperature: float = 0.1,
        max_tokens: int = 750,
    ) -> BatchJobInfo:
        if not items:
            raise ValueError("Impossible de soumettre un batch vide.")
        lines = []
        for it in items:
            req_obj = self.build_generate_request(it, temperature=temperature, max_tokens=max_tokens)
            lines.append(json.dumps({"key": it.custom_id, "request": req_obj}, ensure_ascii=False))
        jsonl_bytes = ("\n".join(lines) + "\n").encode("utf-8")

        # Si <= 15 Mo et <= 400 requêtes : mode inline direct ; sinon upload Files API
        if len(items) <= 400 and len(jsonl_bytes) < 15_000_000:
            input_config: dict[str, Any] = {
                "requests": {
                    "requests": [
                        {
                            "request": self.build_generate_request(it, temperature=temperature, max_tokens=max_tokens),
                            "metadata": {"key": it.custom_id},
                        }
                        for it in items
                    ]
                }
            }
        else:
            file_name = self._upload_jsonl_file(jsonl_bytes, display_name=f"{display_name}.jsonl")
            input_config = {"file_name": file_name}

        url = f"{GEMINI_BASE}/v1beta/models/{self.spec.model_id}:batchGenerateContent"
        r = requests.post(
            url,
            headers=self._headers(),
            json={"batch": {"display_name": display_name, "input_config": input_config}},
            timeout=180.0,
        )
        if r.status_code not in (200, 201):
            raise RuntimeError(f"Échec soumission batch Gemini (HTTP {r.status_code}): {r.text[:500]}")
        return self._to_batch_info(r.json(), fallback_total=len(items))

    def _to_batch_info(self, data: dict[str, Any], fallback_total: int = 0) -> BatchJobInfo:
        meta = data.get("metadata", {}) or {}
        state = str(meta.get("state") or data.get("state") or "BATCH_STATE_PENDING")
        done = bool(data.get("done", False))
        if done or state == "BATCH_STATE_SUCCEEDED":
            status = "ended"
        elif "FAILED" in state:
            status = "failed"
        elif "CANCELLED" in state or "CANCELED" in state:
            status = "canceled"
        else:
            status = "in_progress"

        stats = meta.get("batchStats", {}) or {}
        total = int(stats.get("requestCount", 0)) or fallback_total
        succeeded = int(stats.get("successfulRequestCount", 0))
        errored = int(stats.get("failedRequestCount", 0))
        resp_obj = data.get("response", {}) or {}
        out_file = resp_obj.get("responsesFile")
        return BatchJobInfo(
            external_batch_id=data["name"],
            provider="gemini",
            model_id=self.spec.model_id,
            status=status,
            total=total,
            succeeded=succeeded,
            errored=errored,
            results_uri=out_file,
            raw_meta=data,
        )

    def get_batch_status(self, external_batch_id: str) -> BatchJobInfo:
        path = external_batch_id if external_batch_id.startswith("batches/") else f"batches/{external_batch_id}"
        r = requests.get(f"{GEMINI_BASE}/v1beta/{path}", headers=self._headers(), timeout=60.0)
        if r.status_code != 200:
            raise RuntimeError(f"Erreur statut batch Gemini (HTTP {r.status_code}): {r.text[:400]}")
        return self._to_batch_info(r.json())

    def collect_batch_results(self, external_batch_id: str) -> list[LLMResponse]:
        info = self.get_batch_status(external_batch_id)
        if info.status != "ended":
            raise RuntimeError(f"Le batch Gemini {external_batch_id} n'est pas terminé (status={info.status}).")
        resp_obj = (info.raw_meta or {}).get("response", {}) or {}

        # Cas 1 : réponses inline
        inlined = (resp_obj.get("inlinedResponses") or {}).get("inlinedResponses")
        if isinstance(inlined, list):
            out: list[LLMResponse] = []
            for entry in inlined:
                cid = (entry.get("metadata") or {}).get("key", "")
                if "response" in entry:
                    out.append(self._parse_generate_response(cid, entry["response"], is_batch=True, latency_s=0.0))
                else:
                    out.append(
                        LLMResponse(False, cid, self.spec.model_id, "", None, 0, 0, error=str(entry.get("error", "failed")))
                    )
            return out

        # Cas 2 : fichier JSONL de sortie
        out_file = info.results_uri
        if not out_file:
            raise RuntimeError("Aucune réponse inline ni fichier responsesFile trouvé dans le batch Gemini.")
        dl_url = f"{GEMINI_BASE}/download/v1beta/{out_file}:download?alt=media"
        r = requests.get(dl_url, headers={"x-goog-api-key": self.api_key}, timeout=300.0)
        if r.status_code != 200:
            raise RuntimeError(f"Erreur téléchargement JSONL Gemini (HTTP {r.status_code}): {r.text[:400]}")
        return self.parse_batch_jsonl(r.text)

    def parse_batch_jsonl(self, jsonl_text: str) -> list[LLMResponse]:
        out: list[LLMResponse] = []
        for line in jsonl_text.splitlines():
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            cid = entry.get("key", "")
            if "response" in entry:
                out.append(self._parse_generate_response(cid, entry["response"], is_batch=True, latency_s=0.0))
            else:
                out.append(
                    LLMResponse(False, cid, self.spec.model_id, "", None, 0, 0, error=str(entry.get("error", "failed")))
                )
        return out
