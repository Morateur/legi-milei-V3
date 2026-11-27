"""
Interface commune aux providers LLM (Claude & Gemini), temps réel et Batch API.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass
import json
from typing import Optional

from ..config import ModelSpec


@dataclass
class BatchItem:
    custom_id: str          # ex: section_id (LEGISCTA...)
    system_prompt: str
    user_prompt: str


@dataclass
class LLMResponse:
    ok: bool
    custom_id: str
    model_used: str
    raw_content: str
    parsed: Optional[dict]
    tokens_in: int              # input non caché
    tokens_out: int
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    latency_s: float = 0.0
    error: Optional[str] = None


@dataclass
class BatchJobInfo:
    external_batch_id: str
    provider: str
    model_id: str
    status: str                 # "in_progress" | "ended" | "failed" | "canceled"
    total: int = 0
    succeeded: int = 0
    errored: int = 0
    results_uri: Optional[str] = None
    raw_meta: Optional[dict] = None


def extract_json(content: str) -> Optional[dict]:
    """Parse tolérant d'un objet JSON unique (gère les fences markdown éventuels)."""
    if not content:
        return None
    c = content.strip()
    if c.startswith("```"):
        parts = c.split("```", 2)
        c = parts[1] if len(parts) > 1 else ""
        if c.lstrip().startswith("json"):
            c = c.lstrip()[4:]
        c = c.strip()
        if "```" in c:
            c = c.split("```", 1)[0].strip()

    obj = None
    try:
        obj = json.loads(c)
    except Exception:
        i = c.find("{")
        j = c.rfind("}")
        if i >= 0 and j > i:
            try:
                obj = json.loads(c[i : j + 1])
            except Exception:
                obj = None

    if isinstance(obj, list) and len(obj) == 1 and isinstance(obj[0], dict):
        obj = obj[0]
    return obj if isinstance(obj, dict) else None


class BaseProvider(ABC):
    def __init__(self, spec: ModelSpec):
        self.spec = spec

    @abstractmethod
    def call_realtime(
        self,
        item: BatchItem,
        *,
        temperature: float = 0.1,
        max_tokens: int = 750,
        timeout: float = 90.0,
    ) -> LLMResponse:
        ...

    @abstractmethod
    def submit_batch(
        self,
        items: list[BatchItem],
        *,
        display_name: str,
        temperature: float = 0.1,
        max_tokens: int = 750,
    ) -> BatchJobInfo:
        ...

    @abstractmethod
    def get_batch_status(self, external_batch_id: str) -> BatchJobInfo:
        ...

    @abstractmethod
    def collect_batch_results(self, external_batch_id: str) -> list[LLMResponse]:
        ...
