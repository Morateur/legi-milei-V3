"""
Estimateur de coûts et planificateur budgétaire (ex: budget 30 $ puis suite par vagues).
Utilise les volumes réels mesurés en v1 (`data/v1_baseline/summary-by-code.csv`)
pour produire des estimations fiables avant même de dépenser 1 centime.
"""
from __future__ import annotations
from dataclasses import dataclass

from . import codes as _codes
from .config import MODELS, WAVES, ModelSpec, resolve_model
from .prompting import SYSTEM_PROMPT_V2
from .extractor import estimate_tokens

# En v1, le prompt système + template représentait ~650 tokens/section.
V1_STATIC_OVERHEAD_PER_SECTION = 650
# En v2, sortie enrichie (scores + véhicule + articles_cles) ≈ ~1.35x la sortie v1 (~255 tok/section).
V2_OUTPUT_EXPANSION = 1.35
# Part estimée de cache hits sur le prompt système en Batch API (prudent : 85%, réaliste : 90-95%)
CONSERVATIVE_CACHE_HIT_RATE = 0.85


@dataclass
class CodeCostEstimate:
    slug: str
    titre: str
    sections: int
    articles: int
    dynamic_in_tokens: int
    cached_in_tokens: int
    out_tokens: int
    cost_batch_cache_usd: float
    cost_realtime_cache_usd: float
    cost_realtime_nocache_usd: float


def estimate_code_cost(
    slug: str,
    model: ModelSpec,
    *,
    v1_summary: dict[str, dict] | None = None,
    cache_hit_rate: float = CONSERVATIVE_CACHE_HIT_RATE,
) -> CodeCostEstimate:
    summary = v1_summary if v1_summary is not None else _codes.load_v1_summary()
    sys_tokens = estimate_tokens(SYSTEM_PROMPT_V2)

    if slug in summary:
        row = summary[slug]
        sec = row["sections"]
        art = row["articles"]
        dyn_in = max(sec * 250, row["tokens_in"] - sec * V1_STATIC_OVERHEAD_PER_SECTION)
        out_tok = int(row["tokens_out"] * V2_OUTPUT_EXPANSION)
        titre = row["code_titre"]
    else:
        # Fallback si code non présent dans summary v1 : estimation par inventaire
        leaves = _codes.load_leaf_rows(slug)
        sec = len(leaves)
        art = sum(r["nb_articles"] for r in leaves)
        dyn_in = sec * 900
        out_tok = sec * 255
        titre = _codes.CODES[slug]["titre"]

    total_sys_tokens = sec * sys_tokens
    # En mode cache : 1er appel écrit le cache, ensuite cache_hit_rate hits, le reste en base input
    cache_read = int(total_sys_tokens * cache_hit_rate)
    cache_miss = total_sys_tokens - cache_read
    cache_write = sys_tokens * max(1, sec // 500)  # rafraîchissements ponctuels de TTL

    cost_batch = model.compute_cost(
        tokens_in=dyn_in + cache_miss,
        tokens_out=out_tok,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        is_batch=True,
    )
    cost_rt_cache = model.compute_cost(
        tokens_in=dyn_in + cache_miss,
        tokens_out=out_tok,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        is_batch=False,
    )
    cost_rt_nocache = model.compute_cost(
        tokens_in=dyn_in + total_sys_tokens,
        tokens_out=out_tok,
        cache_read_tokens=0,
        cache_write_tokens=0,
        is_batch=False,
    )

    return CodeCostEstimate(
        slug=slug,
        titre=titre,
        sections=sec,
        articles=art,
        dynamic_in_tokens=dyn_in,
        cached_in_tokens=cache_read,
        out_tokens=out_tok,
        cost_batch_cache_usd=cost_batch,
        cost_realtime_cache_usd=cost_rt_cache,
        cost_realtime_nocache_usd=cost_rt_nocache,
    )


def estimate_targets(
    slugs: list[str],
    model_name: str,
) -> tuple[list[CodeCostEstimate], dict]:
    spec = resolve_model(model_name)
    v1_sum = _codes.load_v1_summary()
    items = [estimate_code_cost(s, spec, v1_summary=v1_sum) for s in slugs]
    totals = {
        "model": spec.display_name,
        "model_alias": spec.alias,
        "model_id": spec.model_id,
        "codes": len(items),
        "sections": sum(i.sections for i in items),
        "articles": sum(i.articles for i in items),
        "dynamic_in_tokens": sum(i.dynamic_in_tokens for i in items),
        "cached_in_tokens": sum(i.cached_in_tokens for i in items),
        "out_tokens": sum(i.out_tokens for i in items),
        "cost_batch_cache_usd": sum(i.cost_batch_cache_usd for i in items),
        "cost_realtime_cache_usd": sum(i.cost_realtime_cache_usd for i in items),
        "cost_realtime_nocache_usd": sum(i.cost_realtime_nocache_usd for i in items),
    }
    return items, totals


def estimate_waves(model_name: str) -> list[dict]:
    out = []
    for wname, wcfg in WAVES.items():
        _, tot = estimate_targets(wcfg["slugs"], model_name)
        out.append({
            "wave": wname,
            "titre": wcfg["titre"],
            "codes": tot["codes"],
            "sections": tot["sections"],
            "cost_batch_cache_usd": tot["cost_batch_cache_usd"],
            "cost_realtime_cache_usd": tot["cost_realtime_cache_usd"],
        })
    return out


def plan_hybrid_budget(
    budget_usd: float,
    pass1_model: str = "claude-haiku",
    pass2_model: str = "claude-sonnet",
) -> dict:
    """Calcule la couverture exacte d'une stratégie hybride 2 passes pour un budget donné."""
    all_slugs = _codes.active_slugs()
    _, p1_tot = estimate_targets(all_slugs, pass1_model)
    _, p2_tot = estimate_targets(all_slugs, pass2_model)

    p1_cost = p1_tot["cost_batch_cache_usd"]
    remaining = max(0.0, budget_usd - p1_cost)
    p2_full_cost = p2_tot["cost_batch_cache_usd"]
    p2_coverage_pct = min(100.0, (remaining / p2_full_cost) * 100.0) if p2_full_cost > 0 else 0.0
    p2_sections = int(p1_tot["sections"] * (p2_coverage_pct / 100.0))

    return {
        "budget_usd": budget_usd,
        "pass1_model": p1_tot["model"],
        "pass1_cost_usd": p1_cost,
        "pass1_sections": p1_tot["sections"],
        "remaining_for_pass2_usd": remaining,
        "pass2_model": p2_tot["model"],
        "pass2_full_cost_usd": p2_full_cost,
        "pass2_coverage_pct": p2_coverage_pct,
        "pass2_sections_est": p2_sections,
    }


def compare_all_models(slugs: list[str] | None = None) -> list[dict]:
    target_slugs = slugs or _codes.active_slugs()
    rows = []
    for alias in MODELS:
        _, tot = estimate_targets(target_slugs, alias)
        rows.append(tot)
    return rows
