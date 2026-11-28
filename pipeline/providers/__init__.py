"""Factory de providers (Claude / Gemini / Mistral)."""
from __future__ import annotations

from ..config import ModelSpec
from .base import BaseProvider, BatchItem, BatchJobInfo, LLMResponse
from .claude import ClaudeProvider
from .gemini import GeminiProvider
from .mistral import MistralProvider


def make_provider(spec: ModelSpec) -> BaseProvider:
    if spec.provider == "claude":
        return ClaudeProvider(spec)
    if spec.provider == "gemini":
        return GeminiProvider(spec)
    if spec.provider == "mistral":
        return MistralProvider(spec)
    raise ValueError(f"Provider non supporté: {spec.provider}")


__all__ = [
    "BaseProvider",
    "BatchItem",
    "BatchJobInfo",
    "LLMResponse",
    "ClaudeProvider",
    "GeminiProvider",
    "MistralProvider",
    "make_provider",
]
