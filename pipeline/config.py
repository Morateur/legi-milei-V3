"""
Configuration centrale v2 : catalogue de modèles, tarifs API (nov. 2026), vagues de codes.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
INVENTORY_DIR = PROJECT_ROOT / "inventory"
V1_BASELINE_DIR = PROJECT_ROOT / "data" / "v1_baseline"
DB_PATH = PROJECT_ROOT / "db" / "legi_milei_v2.sqlite"
BATCHES_DIR = PROJECT_ROOT / "batches"
REPORTS_DIR = PROJECT_ROOT / "reports"

GRID_VERSION = "milei-v3.2"
PROMPT_VERSION = "v3.2"


@dataclass(frozen=True)
class ModelSpec:
    alias: str
    provider: str           # "claude" | "gemini"
    model_id: str
    display_name: str
    input_per_m: float      # USD / 1M input tokens (standard)
    output_per_m: float     # USD / 1M output tokens (standard)
    cache_read_per_m: float # USD / 1M cached input read tokens (standard)
    cache_write_mult: float # multiplier on standard input for cache creation (Claude 1.25x, Gemini 1.0x implicit)
    batch_discount: float   # 0.5 = 50% off in Batch API
    context_window: int
    supports_explicit_cache: bool
    notes: str = ""

    def compute_cost(
        self,
        tokens_in: int,
        tokens_out: int,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
        is_batch: bool = False,
    ) -> float:
        """Calcule le coût exact en USD (stacking Batch API + Prompt Caching)."""
        mult = self.batch_discount if is_batch else 1.0
        # tokens_in représente les tokens d'entrée NON cachés (base input)
        base_in_cost = (tokens_in / 1_000_000) * self.input_per_m
        cache_read_cost = (cache_read_tokens / 1_000_000) * self.cache_read_per_m
        cache_write_cost = (cache_write_tokens / 1_000_000) * (self.input_per_m * self.cache_write_mult)
        out_cost = (tokens_out / 1_000_000) * self.output_per_m
        return (base_in_cost + cache_read_cost + cache_write_cost + out_cost) * mult


# Catalogue officiel (tarifs vérifiés novembre 2026)
MODELS: dict[str, ModelSpec] = {
    # --- Anthropic Claude ---
    "claude-haiku": ModelSpec(
        alias="claude-haiku",
        provider="claude",
        model_id="claude-haiku-5-5",
        display_name="Claude Haiku 5.5",
        input_per_m=0.10,
        output_per_m=0.50,
        cache_read_per_m=0.01,
        cache_write_mult=1.25,
        batch_discount=0.5,
        context_window=200_000,
        supports_explicit_cache=True,
        notes="Ultra-économique (~5$ pour les 69 codes en Batch+Cache). Idéal Passe 1.",
    ),
    "claude-sonnet": ModelSpec(
        alias="claude-sonnet",
        provider="claude",
        model_id="claude-sonnet-5-5",
        display_name="Claude Sonnet 5.5",
        input_per_m=2.00,
        output_per_m=10.00,
        cache_read_per_m=0.10,
        cache_write_mult=1.25,
        batch_discount=0.5,
        context_window=200_000,
        supports_explicit_cache=True,
        notes="Meilleur équilibre finesse juridique / coût. Idéal Passe 2 ou codes phares.",
    ),
    "claude-opus": ModelSpec(
        alias="claude-opus",
        provider="claude",
        model_id="claude-opus-5-5",
        display_name="Claude Opus 5.5",
        input_per_m=4.00,
        output_per_m=20.00,
        cache_read_per_m=0.20,
        cache_write_mult=1.25,
        batch_discount=0.5,
        context_window=200_000,
        supports_explicit_cache=True,
        notes="Raisonnement juridique maximal. Pertinent sur les sections constitutionnelles/critiques.",
    ),
    # --- Google Gemini ---
    "gemini-flash-lite": ModelSpec(
        alias="gemini-flash-lite",
        provider="gemini",
        model_id="gemini-3.5-flash-lite",
        display_name="Gemini 3.5 Flash-Lite",
        input_per_m=0.10,
        output_per_m=0.40,
        cache_read_per_m=0.01,
        cache_write_mult=1.0,
        batch_discount=0.5,
        context_window=1_000_000,
        supports_explicit_cache=False,
        notes="Entrée de gamme Gemini très rapide (~5.5$ les 69 codes en Batch).",
    ),
    "gemini-flash": ModelSpec(
        alias="gemini-flash",
        provider="gemini",
        model_id="gemini-3.8-flash",
        display_name="Gemini 3.8 Flash",
        input_per_m=0.75,
        output_per_m=3.75,
        cache_read_per_m=0.075,
        cache_write_mult=1.0,
        batch_discount=0.5,
        context_window=1_000_000,
        supports_explicit_cache=False,
        notes="Tarif promo jusqu'au 31/12/2026 (~45$ les 69 codes en Batch). Excellent rapport qualité/prix.",
    ),
    "gemini-hydrogen": ModelSpec(
        alias="gemini-hydrogen",
        provider="gemini",
        model_id="gemini-4-hydrogen",
        display_name="Gemini 4 Hydrogen",
        input_per_m=1.50,
        output_per_m=7.50,
        cache_read_per_m=0.15,
        cache_write_mult=1.0,
        batch_discount=0.5,
        context_window=1_000_000,
        supports_explicit_cache=False,
        notes="Modèle Flash nouvelle génération Gemini 4 (~91$ les 69 codes en Batch).",
    ),
    "gemini-pro": ModelSpec(
        alias="gemini-pro",
        provider="gemini",
        model_id="gemini-3.1-pro-preview",
        display_name="Gemini 3.1 Pro",
        input_per_m=2.00,
        output_per_m=12.00,
        cache_read_per_m=0.20,
        cache_write_mult=1.0,
        batch_discount=0.5,
        context_window=1_000_000,
        supports_explicit_cache=False,
        notes="Raisonnement approfondi Gemini (~132$ les 69 codes en Batch).",
    ),
    "gemini-argon": ModelSpec(
        alias="gemini-argon",
        provider="gemini",
        model_id="gemini-4-argon",
        display_name="Gemini 4 Argon",
        input_per_m=2.00,
        output_per_m=10.00,
        cache_read_per_m=0.20,
        cache_write_mult=1.0,
        batch_discount=0.5,
        context_window=1_000_000,
        supports_explicit_cache=False,
        notes="Modèle frontier Gemini 4 (tarif de lancement ~116$ les 69 codes en Batch).",
    ),
    # --- Mistral AI ---
    "mistral-large": ModelSpec(
        alias="mistral-large",
        provider="mistral",
        model_id="mistral-large-4",
        display_name="Mistral Large 4",
        input_per_m=0.70,
        output_per_m=2.10,
        cache_read_per_m=0.07,
        cache_write_mult=1.0,
        batch_discount=0.5,
        context_window=256_000,
        supports_explicit_cache=False,
        notes="Flagship Mistral 2026 (~25-30$ les 69 codes en Batch). Très fort en droit français.",
    ),
    "mistral-medium": ModelSpec(
        alias="mistral-medium",
        provider="mistral",
        model_id="mistral-medium-3.5",
        display_name="Mistral Medium 3.5",
        input_per_m=0.40,
        output_per_m=1.20,
        cache_read_per_m=0.04,
        cache_write_mult=1.0,
        batch_discount=0.5,
        context_window=256_000,
        supports_explicit_cache=False,
        notes="Intermédiaire rapide Mistral (~15$ les 69 codes en Batch).",
    ),
}


def resolve_model(name: str) -> ModelSpec:
    """Résout un alias ('claude-sonnet') ou un model_id exact ('claude-sonnet-5-5')."""
    if name in MODELS:
        return MODELS[name]
    for spec in MODELS.values():
        if spec.model_id == name:
            return spec
    raise ValueError(f"Modèle inconnu: {name!r}. Disponibles: {', '.join(MODELS)}")


# Découpage en 5 vagues thématiques pour avancer morceau par morceau selon le budget
WAVES: dict[str, dict] = {
    "vague1_coeur": {
        "titre": "Vague 1 — Cœur juridique & économique (~10 codes phares)",
        "description": "Les codes les plus structurants pour la société, l'entreprise et le débat public.",
        "slugs": [
            "code_civil",
            "code_penal",
            "code_commerce",
            "code_travail",
            "code_impots",
            "code_urbanisme",
            "code_construction",
            "code_consommation",
            "code_commande_publique",
            "code_defense",
        ],
    },
    "vague2_economie_env": {
        "titre": "Vague 2 — Économie, finance, énergie & environnement",
        "description": "Régulation économique, financière, environnementale et sectorielle majeure.",
        "slugs": [
            "code_environnement",
            "code_monetaire",
            "code_energie",
            "code_assurances",
            "code_propriete_intel",
            "code_transports",
            "code_rural",
            "code_impositions_biens_services",
            "livre_proc_fiscales",
            "code_douanes",
        ],
    },
    "vague3_social_public": {
        "titre": "Vague 3 — Social, santé, éducation & administration",
        "description": "Sphère sociale, collectivités locales et fonction publique.",
        "slugs": [
            "code_sante_publique",
            "code_secu_sociale",
            "code_cgct",
            "code_education",
            "code_action_sociale",
            "code_fonction_publique",
            "code_crpa",
            "code_cgppp",
            "code_pensions_civ_mil",
            "code_mutualite",
        ],
    },
    "vague4_regalien_justice": {
        "titre": "Vague 4 — Justice, sécurité, procédures & souveraineté",
        "description": "Appareil judiciaire, sécurité intérieure, immigration et élections.",
        "slugs": [
            "code_proc_pen",
            "code_proc_civ",
            "code_proc_civ_exec",
            "code_securite_interieure",
            "code_ceseda",
            "code_justice_admin",
            "code_org_judiciaire",
            "code_juridictions_fin",
            "code_penitentiaire",
            "code_justice_pen_mineurs",
            "code_justice_militaire",
            "code_electoral",
            "code_route",
            "code_expropriation",
        ],
    },
    "vague5_sectoriels_annexes": {
        "titre": "Vague 5 — Sectoriels, niches, outre-mer & annexes CGI",
        "description": "Codes sectoriels restants, annexes fiscales et adaptations territoriales.",
        "slugs": [
            "code_cinema",
            "code_tourisme",
            "code_sport",
            "code_patrimoine",
            "code_recherche",
            "code_artisanat",
            "code_forestier_nouveau",
            "code_minier_nouveau",
            "code_postes",
            "code_voirie_routiere",
            "code_service_national",
            "code_pensions_mil_inv",
            "code_legion_honneur",
            "code_communes_nc",
            "code_douanes_mayotte",
            "code_deontologie_archi",
            "code_pensions_marins",
            "code_aviation_civile",
            "code_instruments_mon",
            "code_domaine_mayotte",
            "code_marine_marchande",
            "cgi_annexe_1",
            "cgi_annexe_2",
            "cgi_annexe_3",
            "cgi_annexe_4",
        ],
    },
}
