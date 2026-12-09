#!/usr/bin/env python3
"""
Audit Grammaire Institutionnelle (Crawford & Ostrom -> IG 2.0) & RegData France (0 €, 69 codes)
===============================================================================================
Applique les cadres académiques *Institutional Grammar 2.0* (ADICO : Attributes, Deontic, aIm,
Conditions, Or-else + règles régulatives vs constitutives) et *RegData* (Mercatus Center) aux
69 codes officiels français en vigueur (~159 000 articles `VIGUEUR`, coût 0 €) :

  Axe 1 — Indice déontique « RegData France » par code :
    - Obligations (`MUST`), Interdictions (`MUST_NOT`), Autorisations préalables / agréments (`PRIOR_AUTH`),
      Permissions / libertés (`MAY`), Clauses supplétives (`SUPPLETIVE`).
    - Attribution des acteurs (`Attributes A`) : charge portée par le secteur privé / citoyens vs administration.
    - Densité normative normalisée (restrictions / 1 000 mots) et ratio de contrainte.

  Axe 2 — Règles constitutives IG 2.0 (cartographie du « millefeuille d'instances ») :
    - Extraction automatique des commissions, conseils, comités, hauts conseils, agences, autorités,
      observatoires, offices, fonds et établissements publics institués ou créés dans les 69 codes.

  Axe 3 — Normes programmatiques & obligations sans sanction apparente (`D = MUST`, `O = Ø`) :
    - Recensement des rapports obligatoires au Parlement, plans, schémas, chartes et stratégies
      inscrits dans les codes sans clause de sanction (`Or else`) associée, ainsi que le taux global
      de présence d'un `Or else` explicite par code.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import time
import unicodedata

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.codes import CODES

VIGUEUR_CACHE = PROJECT_ROOT / "db" / "legi_vigueur_cache.json"
OUT_JSON = PROJECT_ROOT / "db" / "legi_ig2_regdata.json"
OUT_SUMMARY = PROJECT_ROOT / "data" / "ig2_regdata_summary.json"


def _strip_accents_lower(s: str) -> str:
    nfd = unicodedata.normalize("NFD", s or "")
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").lower()


# ---------------------------------------------------------------------------
# Axe 1 : Opérateurs déontiques IG 2.0 / RegData (français législatif)
# ---------------------------------------------------------------------------
_RE_MUST_NOT = re.compile(
    r"\b(?:"
    r"il\s+est\s+interdit|est\s+interdit[e]?|sont\s+interdit[e]?s|"
    r"nul\s+ne\s+peut|ne\s+peut\s+pas|ne\s+peuvent\s+pas|"
    r"ne\s+peut\s+(?:etre\s+)?[^.;]{0,35}?\bqu[e']|ne\s+peuvent\s+(?:etre\s+)?[^.;]{0,35}?\bqu[e']|"
    r"ne\s+doit\s+pas|ne\s+doivent\s+pas|"
    r"est\s+prohibe[e]?|sont\s+prohibe[e]?s|interdiction\s+d[e']"
    r")\b",
    re.IGNORECASE,
)

# Exclure "ne doit pas" déjà compté dans MUST_NOT via lookbehind simple
_RE_MUST = re.compile(
    r"(?<!ne\s)\b(?:"
    r"est\s+tenu[e]?\s+d[e']|sont\s+tenu[e]?s\s+d[e']|"
    r"doit(?!\s+pas)\b|doivent(?!\s+pas)\b|"
    r"devra(?!\s+pas)\b|devront(?!\s+pas)\b|"
    r"obligatoirement|est\s+obligatoire|sont\s+obligatoires|"
    r"il\s+incombe|est\s+soumis[e]?\s+a\s+l'obligation|sont\s+soumis[e]?s\s+a\s+l'obligation|"
    r"a\s+peine\s+d[e']"
    r")",
    re.IGNORECASE,
)

_RE_PRIOR_AUTH = re.compile(
    r"\b(?:"
    r"autorisation\s+prealable|soumis[e]?s?\s+a\s+(?:une\s+)?autorisation|"
    r"soumis[e]?s?\s+a\s+(?:un\s+)?agrement|agrement\s+prealable|"
    r"declaration\s+prealable|soumis[e]?s?\s+a\s+(?:une\s+)?declaration|"
    r"habilitation\s+prealable|soumis[e]?s?\s+a\s+(?:une\s+)?habilitation|"
    r"soumis[e]?s?\s+a\s+(?:une\s+)?homologation|licence\s+d'exploitation|"
    r"recepisse\s+de\s+declaration"
    r")\b",
    re.IGNORECASE,
)

# Permissions / libertés (exclut "ne peut" / "ne peuvent" qui sont restrictifs)
_RE_MAY = re.compile(
    r"(?<!ne\s)\b(?:"
    r"peut(?!\s+pas|\s+etre\s+inf|\s+exceder|\s+que)\b|"
    r"peuvent(?!\s+pas|\s+exceder|\s+que)\b|"
    r"a\s+la\s+faculte|ont\s+la\s+faculte|"
    r"est\s+autorise[e]?\s+a|sont\s+autorise[e]?s\s+a|"
    r"est\s+libre\s+de|librement"
    r")\b",
    re.IGNORECASE,
)

# Clauses supplétives (liberté contractuelle / dérogation par accord)
_RE_SUPPLETIVE = re.compile(
    r"\b(?:"
    r"sauf\s+convention\s+contraire|sauf\s+stipulation[s]?\s+contraire[s]?|"
    r"sauf\s+clause[s]?\s+contraire[s]?|sauf\s+accord\s+contraire|"
    r"a\s+defaut\s+de\s+convention|a\s+defaut\s+d'accord|"
    r"a\s+defaut\s+de\s+stipulation"
    r")\b",
    re.IGNORECASE,
)

# Acteurs IG 2.0 (Attributes A)
_RE_ACTOR_PRIVATE = re.compile(
    r"\b(?:"
    r"employeur[s]?|entreprise[s]?|societe[s]?|commercant[s]?|exploitant[s]?|"
    r"proprietaire[s]?|bailleur[s]?|locataire[s]?|salarie[s]?|contribuable[s]?|"
    r"professionnel[s]?|producteur[s]?|fabricant[s]?|constructeur[s]?|"
    r"prestataire[s]?|operateur[s]?|artisan[s]?|agriculteur[s]?|consommateur[s]?|"
    r"assureur[s]?|vendeur[s]?|acheteur[s]?|association[s]?|particulier[s]?"
    r")\b",
    re.IGNORECASE,
)

_RE_ACTOR_PUBLIC = re.compile(
    r"\b(?:"
    r"prefet[s]?|ministre[s]?|maire[s]?|autorite\s+administrative|"
    r"etablissement\s+public|collectivite[s]?\s+territoriale[s]?|"
    r"directeur\s+general|inspecteur[s]?|commission[s]?|agence[s]?|"
    r"juge[s]?|tribunal|procureur|conseil\s+d'etat|etat|commune[s]?|departement[s]?|region[s]?"
    r")\b",
    re.IGNORECASE,
)

# Sanction explicite (Or else — O dans ADICO)
_RE_SANCTION = re.compile(
    r"\b(?:"
    r"amende[s]?|emprisonnement|puni[e]?s?\s+de|passible[s]?\s+de|"
    r"sanction[s]?\s+(?:penale|administrative|disciplinaire|pecuniaire|financiere)|"
    r"penalite[s]?|majoration[s]?\s+de|astreinte[s]?|"
    r"a\s+peine\s+de\s+(?:nullite|decheance|forclusion|irrecevabilite)|"
    r"est\s+nul(?:le)?\s+de\s+plein\s+droit|retrait\s+d'agrement|"
    r"retrait\s+de\s+l'autorisation|suspension\s+de\s+l'autorisation|"
    r"fermeture\s+administrative|interdiction\s+d'exercer"
    r")\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Axe 2 : Règles constitutives IG 2.0 (création d'instances publiques)
# ---------------------------------------------------------------------------
_ENTITY_KIND_PAT = (
    r"haut\s+conseil|haute\s+autorite|autorite\s+(?:administrative|publique|de\s+regulation|nationale|independante)|"
    r"commission\s+(?:nationale|regionale|departementale|superieure|consultative|paritaire|administrative|speciale|technique|d'examen|de\s+[a-zàâéèêëîïôùûüç'-]+)|"
    r"comite\s+(?:national|regional|departemental|consultatif|technique|scientifique|strategique|d'orientation|de\s+[a-zàâéèêëîïôùûüç'-]+)|"
    r"conseil\s+(?:national|superieur|regional|departemental|consultatif|scientifique|d'orientation|economique|de\s+[a-zàâéèêëîïôùûüç'-]+)|"
    r"agence\s+(?:nationale|regionale|francaise|de\s+[a-zàâéèêëîïôùûüç'-]+)|"
    r"observatoire\s+(?:national|regional|departemental|de\s+[a-zàâéèêëîïôùûüç'-]+)|"
    r"conference\s+(?:nationale|regionale|territoriale|departementale|de\s+[a-zàâéèêëîïôùûüç'-]+)|"
    r"etablissement\s+public\s+(?:national|administratif|industriel|de\s+l'etat|d'etat|local|a\s+caractere)|"
    r"office\s+(?:national|francais|public)|"
    r"institut\s+(?:national|francais|public)|"
    r"centre\s+(?:national|technique|regional)|"
    r"fonds\s+(?:national|de\s+garantie|de\s+soutien|de\s+compensation|de\s+solidarite|d'indemnisation|d'intervention|special)|"
    r"delegation\s+(?:interministerielle|nationale|generale)|"
    r"mediateur\s+(?:national|de\s+la|des\s+)"
)

_RE_CONSTITUTIVE = re.compile(
    r"\b(?:il\s+est\s+(?:institue|cree|etabli)|est\s+(?:instituee?|creee?)|"
    r"sont\s+(?:instituee?s|creee?s))[\s,]+"
    r"(?:(?:aupres|dans\s+chaque|au\s+sein|pour\s+chaque|par\s+region|par\s+departement)[^.;:()\n]{0,85}?,\s*)?"
    r"(?:un|une|des|le|la|l')\s*"
    r"(?P<entity>(?:" + _ENTITY_KIND_PAT + r")[^,.;:()\n]{0,85})",
    re.IGNORECASE,
)

# Forme sujet avant verbe : "L'Agence nationale ... est un établissement public" / "Le Haut Conseil ... est institué auprès"
_RE_CONSTITUTIVE_SUBJ = re.compile(
    r"(?:^|[.;]\s+)(?:le|la|l'|un|une)\s+"
    r"(?P<entity>(?:" + _ENTITY_KIND_PAT + r")[^,.;:()\n]{2,80})\s+"
    r"(?:est\s+(?:instituee?|creee?|placee?\s+aupres|une?\s+autorite\s+administrative|une?\s+autorite\s+publique|un\s+etablissement\s+public))",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Axe 3 : Obligations programmatiques sans sanction (`D = MUST`, `O = Ø`)
# (rapports obligatoires au Parlement, stratégies, schémas, chartes)
# ---------------------------------------------------------------------------
_RE_PARLIAMENT_REPORT = re.compile(
    r"\b(?:remet|presente|adresse|transmet|depose)\s+(?:chaque\s+annee\s+|annuellement\s+|tous\s+les\s+\w+\s+ans\s+)?"
    r"(?:(?:au\s+parlement|aux\s+commissions\s+permanentes|au\s+gouvernement\s+et\s+au\s+parlement)[^.;]{0,90}?\brapport\b"
    r"|un\s+rapport[^.;]{0,90}?\bau\s+parlement\b)"
    r"|\brapport\s+(?:annuel\s+)?(?:remis|presente|adresse|transmis)\s+au\s+parlement\b"
    r"|\ble\s+gouvernement\s+(?:remet|presente|transmet|adresse)\s+[^.;]{0,60}?\bau\s+parlement\b[^.;]{0,60}?\brapport\b",
    re.IGNORECASE,
)

_RE_STRATEGY_PLAN = re.compile(
    r"\b(?:elabore|etablit|adopte|arrete|definit)\s+(?:une\s+|un\s+|la\s+|le\s+)?"
    r"(?:strategie\s+nationale|plan\s+national|plan\s+regional|schema\s+national|schema\s+regional|"
    r"charte\s+nationale|feuille\s+de\s+route)\b",
    re.IGNORECASE,
)

_WORD_RE = re.compile(r"[a-zàâéèêëîïôùûüç0-9'-]+", re.IGNORECASE)


def _classify_entity_family(name_norm: str) -> str:
    if name_norm.startswith("haut conseil") or name_norm.startswith("conseil"):
        return "Conseil / Haut conseil"
    if name_norm.startswith("commission"):
        return "Commission"
    if name_norm.startswith("comite"):
        return "Comité"
    if name_norm.startswith("haute autorite") or name_norm.startswith("autorite") or name_norm.startswith("agence"):
        return "Autorité / Agence"
    if name_norm.startswith("fonds"):
        return "Fonds public"
    if name_norm.startswith("observatoire") or name_norm.startswith("conference"):
        return "Observatoire / Conférence"
    if name_norm.startswith(("etablissement", "office", "institut", "centre")):
        return "Établissement / Office / Institut"
    return "Délégation / Médiateur / Autre"


def _clean_entity_name(raw_orig: str) -> str:
    s = " ".join(raw_orig.split()).strip(" ,.;:-")
    # Couper sur les clauses relatives longues ("qui ...", "chargé de ...", "dont ...", "composé ...")
    s = re.split(
        r"\s+(?:qui\s+|dont\s+|charge[e]?s?\s+d|compose[e]?s?\s+d|preside[e]?s?\s+par|"
        r"place[e]?s?\s+aupres|dote[e]?s?\s+d|ayant\s+pour|destine[e]?s?\s+a|appele[e]?s?\s+a|"
        r"regi[e]?s?\s+par|afin\s+de|en\s+vue\s+de|comprenant\s+)",
        s,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip(" ,.;:-")
    # Couper si finit par un mot-outil orphelin
    s = re.sub(r"\s+(?:et|ou|de|du|des|d'|à|au|aux|pour|par|en|sur|dans|avec|le|la|les|un|une)$", "", s, flags=re.IGNORECASE).strip()
    return s


def analyze_articles(articles: list[dict]) -> dict:
    t0 = time.time()
    by_code: dict[str, dict] = defaultdict(lambda: {
        "articles": 0,
        "words": 0,
        "must": 0,
        "must_not": 0,
        "prior_auth": 0,
        "may": 0,
        "suppletive": 0,
        "arts_with_restriction": 0,
        "arts_private_burden": 0,
        "arts_public_only_burden": 0,
        "arts_with_sanction": 0,
        "constitutive_count": 0,
        "parliament_reports": 0,
        "strategies_plans": 0,
    })

    constitutive_entities: list[dict] = []
    seen_entity_keys: set[tuple[str, str]] = set()
    entity_family_counts: Counter[str] = Counter()
    entity_norm_codes: dict[str, set[str]] = defaultdict(set)

    parliament_reports: list[dict] = []
    strategies_plans_no_sanction: list[dict] = []

    for a in articles:
        slug = a.get("code_slug") or ""
        txt = a.get("text") or ""
        if not slug or len(txt) < 20:
            continue
        norm = _strip_accents_lower(txt)
        words = len(_WORD_RE.findall(txt))

        st = by_code[slug]
        st["articles"] += 1
        st["words"] += words

        n_mn = len(_RE_MUST_NOT.findall(norm))
        n_m = len(_RE_MUST.findall(norm))
        n_pa = len(_RE_PRIOR_AUTH.findall(norm))
        n_may = len(_RE_MAY.findall(norm))
        n_sup = len(_RE_SUPPLETIVE.findall(norm))

        st["must_not"] += n_mn
        st["must"] += n_m
        st["prior_auth"] += n_pa
        st["may"] += n_may
        st["suppletive"] += n_sup

        has_rest = (n_mn + n_m + n_pa) > 0
        has_sanction = bool(_RE_SANCTION.search(norm))
        if has_sanction:
            st["arts_with_sanction"] += 1

        if has_rest:
            st["arts_with_restriction"] += 1
            has_priv = bool(_RE_ACTOR_PRIVATE.search(norm))
            has_pub = bool(_RE_ACTOR_PUBLIC.search(norm))
            if has_priv:
                st["arts_private_burden"] += 1
            elif has_pub:
                st["arts_public_only_burden"] += 1

        # Axe 2 : Règles constitutives (création d'instances — verbe avant ou après sujet)
        if "institu" in norm or "cree" in norm or "etabli" in norm or "place" in norm or "autorite" in norm:
            for pat_c in (_RE_CONSTITUTIVE, _RE_CONSTITUTIVE_SUBJ):
                for mc in pat_c.finditer(norm):
                    s0, e0 = mc.start("entity"), mc.end("entity")
                    orig_slice = txt[s0:e0] if abs(len(txt) - len(norm)) < 40 else mc.group("entity")
                    ent_clean = _clean_entity_name(orig_slice)
                    if len(ent_clean) < 12 or len(ent_clean) > 110:
                        continue
                    ent_norm = _strip_accents_lower(ent_clean)
                    key = (slug, ent_norm[:65])
                    if key in seen_entity_keys:
                        continue
                    seen_entity_keys.add(key)
                    fam = _classify_entity_family(ent_norm)
                    st["constitutive_count"] += 1
                    entity_family_counts[fam] += 1
                    entity_norm_codes[ent_norm[:55]].add(slug)
                    constitutive_entities.append({
                        "code_slug": slug,
                        "code_label": CODES.get(slug, {}).get("titre", slug),
                        "art_id": a.get("art_id", ""),
                        "art_num": a.get("num", ""),
                        "entity_name": ent_clean,
                        "entity_family": fam,
                        "snippet": txt[max(0, mc.start() - 25) : min(len(txt), mc.end() + 65)].strip(),
                    })

        # Axe 3 : Rapports obligatoires au Parlement & stratégies nationales sans sanction (`O = Ø`)
        if "parlement" in norm and "rapport" in norm:
            mr = _RE_PARLIAMENT_REPORT.search(norm)
            if mr and not has_sanction:
                st["parliament_reports"] += 1
                parliament_reports.append({
                    "code_slug": slug,
                    "code_label": CODES.get(slug, {}).get("titre", slug),
                    "art_id": a.get("art_id", ""),
                    "art_num": a.get("num", ""),
                    "kind": "RAPPORT_PARLEMENT_SANS_SANCTION",
                    "snippet": txt[max(0, mr.start() - 40) : min(len(txt), mr.end() + 95)].strip(),
                })
        elif ("strategie" in norm or "plan " in norm or "schema " in norm or "charte " in norm) and not has_sanction:
            ms = _RE_STRATEGY_PLAN.search(norm)
            if ms:
                st["strategies_plans"] += 1
                if len(strategies_plans_no_sanction) < 400:
                    strategies_plans_no_sanction.append({
                        "code_slug": slug,
                        "code_label": CODES.get(slug, {}).get("titre", slug),
                        "art_id": a.get("art_id", ""),
                        "art_num": a.get("num", ""),
                        "kind": "PLAN_STRATEGIE_SANS_SANCTION",
                        "snippet": txt[max(0, ms.start() - 40) : min(len(txt), ms.end() + 95)].strip(),
                    })

    # Agrégation finale par code
    code_rows: list[dict] = []
    totals = Counter()
    for slug, st in by_code.items():
        rest = st["must"] + st["must_not"] + st["prior_auth"]
        denom_deontic = rest + st["may"]
        words_k = max(0.001, st["words"] / 1000.0)
        row = {
            "code_slug": slug,
            "code_label": CODES.get(slug, {}).get("titre", slug),
            "articles": st["articles"],
            "words": st["words"],
            "must": st["must"],
            "must_not": st["must_not"],
            "prior_auth": st["prior_auth"],
            "restrictions_total": rest,
            "may": st["may"],
            "suppletive": st["suppletive"],
            "restrictions_per_1000_words": round(rest / words_k, 2),
            "restrictiveness_pct": round(rest * 100.0 / denom_deontic, 1) if denom_deontic else 0.0,
            "private_burden_pct": round(st["arts_private_burden"] * 100.0 / max(1, st["arts_with_restriction"]), 1),
            "sanction_rate_pct": round(st["arts_with_sanction"] * 100.0 / max(1, st["arts_with_restriction"]), 1),
            "constitutive_instances": st["constitutive_count"],
            "parliament_reports": st["parliament_reports"],
            "strategies_plans": st["strategies_plans"],
        }
        code_rows.append(row)
        for k in ("articles", "words", "must", "must_not", "prior_auth", "may", "suppletive",
                  "arts_with_restriction", "arts_private_burden", "arts_public_only_burden",
                  "arts_with_sanction", "constitutive_count", "parliament_reports", "strategies_plans"):
            totals[k] += st[k]

    code_rows.sort(key=lambda r: r["restrictions_total"], reverse=True)
    tot_rest = totals["must"] + totals["must_not"] + totals["prior_auth"]
    tot_deon = tot_rest + totals["may"]

    # Instances mentionnées / créées dans plusieurs codes (chevauchements potentiels)
    multi_code_entities = [
        {"entity_prefix": k, "codes": sorted(v), "n_codes": len(v)}
        for k, v in entity_norm_codes.items()
        if len(v) >= 2
    ]
    multi_code_entities.sort(key=lambda x: (-x["n_codes"], x["entity_prefix"]))

    summary = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_s": round(time.time() - t0, 2),
        "codes_scanned": len(code_rows),
        "articles_scanned": totals["articles"],
        "words_total": totals["words"],
        "deontic_totals": {
            "must": totals["must"],
            "must_not": totals["must_not"],
            "prior_auth": totals["prior_auth"],
            "restrictions_total": tot_rest,
            "may": totals["may"],
            "suppletive": totals["suppletive"],
            "restrictions_per_1000_words": round(tot_rest / max(0.001, totals["words"] / 1000.0), 2),
            "restrictiveness_pct": round(tot_rest * 100.0 / max(1, tot_deon), 1),
            "private_burden_pct": round(totals["arts_private_burden"] * 100.0 / max(1, totals["arts_with_restriction"]), 1),
            "explicit_sanction_rate_pct": round(totals["arts_with_sanction"] * 100.0 / max(1, totals["arts_with_restriction"]), 1),
        },
        "constitutive_instances_total": len(constitutive_entities),
        "constitutive_by_family": dict(entity_family_counts.most_common()),
        "multi_code_instantiated_entities": len(multi_code_entities),
        "parliament_reports_no_sanction_total": len(parliament_reports),
        "strategies_plans_no_sanction_total": totals["strategies_plans"],
        "top_codes_by_restrictions": [
            {k: r[k] for k in ("code_slug", "code_label", "articles", "restrictions_total", "prior_auth", "restrictions_per_1000_words", "restrictiveness_pct", "private_burden_pct", "suppletive", "constitutive_instances")}
            for r in code_rows[:20]
        ],
        "top_codes_by_density": [
            {k: r[k] for k in ("code_slug", "code_label", "articles", "restrictions_per_1000_words", "restrictiveness_pct", "private_burden_pct")}
            for r in sorted([x for x in code_rows if x["articles"] >= 100], key=lambda x: x["restrictions_per_1000_words"], reverse=True)[:15]
        ],
        "top_codes_by_constitutive": [
            {k: r[k] for k in ("code_slug", "code_label", "constitutive_instances", "parliament_reports", "strategies_plans")}
            for r in sorted(code_rows, key=lambda x: x["constitutive_instances"], reverse=True)[:15]
        ],
        "top_codes_by_suppletive": [
            {k: r[k] for k in ("code_slug", "code_label", "suppletive", "articles")}
            for r in sorted(code_rows, key=lambda x: x["suppletive"], reverse=True)[:10]
        ],
    }

    return {
        "summary": summary,
        "by_code": code_rows,
        "constitutive_entities": constitutive_entities,
        "multi_code_entities": multi_code_entities[:100],
        "parliament_reports": parliament_reports,
        "strategies_plans_sample": strategies_plans_no_sanction[:300],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit IG 2.0 (Crawford-Ostrom) & RegData France sur les 69 codes (0 €).")
    parser.add_argument("--cache", type=Path, default=VIGUEUR_CACHE)
    args = parser.parse_args()

    print(f"[IG2] Chargement de {args.cache.name}...", flush=True)
    articles = json.loads(args.cache.read_text(encoding="utf-8"))
    report = analyze_articles(articles)
    s = report["summary"]
    dt = s["deontic_totals"]

    OUT_SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    OUT_SUMMARY.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n================ AUDIT IG 2.0 / REGDATA FRANCE (69 CODES, 0 €) ================")
    print(f"  Codes / Articles VIGUEUR / Mots : {s['codes_scanned']} / {s['articles_scanned']:,} / {s['words_total']:,}")
    print(f"  Restrictions totales (RegData)  : {dt['restrictions_total']:,} (MUST={dt['must']:,} | MUST_NOT={dt['must_not']:,} | PRIOR_AUTH={dt['prior_auth']:,})")
    print(f"  Permissions (MAY) / Supplétives : {dt['may']:,} / {dt['suppletive']:,}")
    print(f"  Densité / Ratio contrainte      : {dt['restrictions_per_1000_words']} / 1000 mots | {dt['restrictiveness_pct']} % contraignant")
    print(f"  Charge secteur privé (A privé)  : {dt['private_burden_pct']} % des articles restrictifs")
    print(f"  Instances créées (Constitutif)  : {s['constitutive_instances_total']:,} {s['constitutive_by_family']}")
    print(f"  Rapports Parlement / Plans Ø O  : {s['parliament_reports_no_sanction_total']:,} rapports | {s['strategies_plans_no_sanction_total']:,} plans/stratégies")
    print(f"  Temps : {s['elapsed_s']}s -> {OUT_SUMMARY}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
