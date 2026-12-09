#!/usr/bin/env python3
"""
Audit avancé du droit français (0 €, 100 % déterministe sur Open Data LEGI DILA)
Inspiré de `cool-japan/legalis` (`legalis-verifier`) et `Kohei-Wada/houritsu` (`upcoming` + `git blame`).

3 modules complémentaires au compilateur 5 familles (`scripts/legi_linter.py`) :
  1. `legalis-verifier` (sur `db/legi_vigueur_cache.json`) :
       - Cycles de renvois (`CIRCULAR_REFERENCE` / `CIRCULAR_DEFINITION`) via Tarjan SCC.
       - « Dead code » législatif (`EXPIRED_TEMPORARY_PROVISION`) : dispositions temporaires
         ou expérimentales à échéance révolue (<= 2023) restées en `VIGUEUR` sans abrogation.
  2. `houritsu` branche `upcoming` (sur `VIGUEUR_DIFF` & `ABROGE_DIFF`) :
       - `UPCOMING_LINK_BREAK` : article `VIGUEUR` citant un article `ABROGE_DIFF` (abrogation
         programmée dans le futur) sans qu'aucune mise à jour `VIGUEUR_DIFF` ne soit prévue.
       - `UPCOMING_VIGUEUR_DIFF_BROKEN_REF` : article `VIGUEUR_DIFF` pas encore entré en vigueur
         mais pointant déjà vers un article `ABROGE` / `PERIME` / `TRANSFERE`.
       - `UPCOMING_VIGUEUR_DIFF_QUALITY` : coquilles, guillemets, institutions supprimées ou
         anachronismes déjà présents dans un texte `VIGUEUR_DIFF` avant son entrée en vigueur.
  3. `houritsu` `git blame` (archéologie des bugs sur `db/legi_linter_report.json`) :
       - Attribue chaque pointeur mort (`dangling_ref_abroge`) et décret zombie (`orphan_decrees`)
         au texte exact (`LOI`, `ORDONNANCE`, `DECRET`, `ARRETE`) qui a abrogé la cible,
         calcule l'âge de chaque bug et l'historique annuel de la dette technique législative.

Usage :
  python scripts/legi_advanced_audit.py --from-cache-only         # Module 1 seul (~15 s)
  python scripts/legi_advanced_audit.py --full                    # 1 passe tar.gz + 3 modules
  python scripts/legi_advanced_audit.py --recompute-from-caches   # 3 modules depuis caches (~20 s)
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
import html
import json
from pathlib import Path
import re
import sys
import tarfile
import time
import xml.etree.ElementTree as ET

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.codes import CODES
from scripts.audit_jurisprudence import (
    build_code_alias_matcher,
    normalize_art_num,
    strip_accents_lower,
)
from scripts.legi_linter import (
    ALIVE_STATES,
    DEAD_STATES,
    DEFUNCT_INSTITUTIONS,
    _DUP_WORD_RE,
    _FRANCS_EXCLUDE_RE,
    _FRANCS_RE,
    _HISTORICAL_CTX_RE,
    _IMPLICIT_PREFIXED_RE,
    _OTHER_TEXT_AFTER_RE,
    _SAME_CODE_RE,
    _TAG_RE,
    _extract_candidate_nums_raw,
    is_legislative_num,
    is_regulatory_num,
)

VIGUEUR_CACHE_PATH = PROJECT_ROOT / "db" / "legi_vigueur_cache.json"
LINTER_REPORT_PATH = PROJECT_ROOT / "db" / "legi_linter_report.json"
TEMPORAL_CACHE_PATH = PROJECT_ROOT / "db" / "legi_temporal_cache.json"
ADVANCED_REPORT_PATH = PROJECT_ROOT / "db" / "legi_advanced_audit.json"
DEFAULT_TAR_PATH = PROJECT_ROOT / "extracted" / "Freemium_legi_global_20261108-140000.tar.gz"

SNAPSHOT_DATE = "2026-11-08"

# ---------------------------------------------------------------------------
# MODULE 1A : Graphe de renvois & détection de cycles (Tarjan SCC)
# ---------------------------------------------------------------------------

_DEF_EDGE_RE = re.compile(
    r"(?:au\s+sens\s+(?:de\s+l'|des\s+)|defini[es]?\s+(?:a\s+l'|aux\s+)|"
    r"prevu[es]?\s+(?:a\s+l'|aux\s+)|mentionne[es]?\s+(?:a\s+l'|aux\s+)|"
    r"dans\s+les\s+conditions\s+(?:prevues|fixees|definies)\s+(?:a\s+l'|aux\s+)|"
    r"calcule[es]?\s+(?:selon|conformement\s+a)\s+l'|"
    r"vise[es]?\s+(?:a\s+l'|aux\s+))",
    re.IGNORECASE,
)

_STRICT_DEF_EDGE_RE = re.compile(
    r"(?:au\s+sens\s+(?:de\s+l'|des\s+)|defini[es]?\s+(?:a\s+l'|aux\s+)|"
    r"entend\s+au\s+sens\s+(?:de\s+l'|des\s+)|"
    r"calcule[es]?\s+(?:selon|en\s+application\s+de)\s+l')",
    re.IGNORECASE,
)


def _extract_article_citations(
    art: dict,
    *,
    forward_pat: re.Pattern,
    reverse_pat: re.Pattern,
    code_tail_pat: re.Pattern,
    alias_to_slug: dict[str, str],
    prefixed_codes: set[str],
) -> list[dict]:
    """Extrait les renvois normatifs actifs d'un article vers (tgt_slug, tgt_norm)."""
    text_orig = art.get("text") or ""
    if not text_orig:
        return []
    norm_text = strip_accents_lower(text_orig)
    if "article" not in norm_text:
        return []

    src_slug = art["code_slug"]
    src_norm = art["norm_num"]
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def _add(tgt_slug: str, raw_c: str, norm_c: str, start: int, end: int, explicit: bool) -> None:
        if not norm_c:
            return
        if tgt_slug == src_slug and norm_c == src_norm:
            return
        if tgt_slug in prefixed_codes and not re.match(r"^(?:LO|L|R|D|A)\d", norm_c):
            return
        ctx = norm_text[max(0, start - 75) : min(len(norm_text), end + 115)]
        if _HISTORICAL_CTX_RE.search(ctx):
            return
        key = (tgt_slug, norm_c)
        if key in seen:
            return
        seen.add(key)
        pre_ctx = norm_text[max(0, start - 65) : start + 15]
        out.append({
            "tgt_code": tgt_slug,
            "tgt_raw": raw_c,
            "tgt_norm": norm_c,
            "explicit": explicit,
            "is_def_strict": bool(_STRICT_DEF_EDGE_RE.search(pre_ctx)),
            "is_def_broad": bool(_DEF_EDGE_RE.search(pre_ctx)),
            "snippet": text_orig[max(0, start - 45) : min(len(text_orig), end + 85)].strip(),
        })

    for m in _SAME_CODE_RE.finditer(norm_text):
        for raw_c, norm_c in _extract_candidate_nums_raw(m.group("arts")):
            _add(src_slug, raw_c, norm_c, m.start(), m.end(), explicit=True)

    for m in forward_pat.finditer(norm_text):
        tgt = alias_to_slug.get(m.group("f_code"))
        if not tgt:
            continue
        for raw_c, norm_c in _extract_candidate_nums_raw(m.group("f_arts")):
            _add(tgt, raw_c, norm_c, m.start(), m.end(), explicit=True)

    if "notamment" in norm_text:
        for m in reverse_pat.finditer(norm_text):
            pref = norm_text[max(0, m.start() - 120) : m.start()]
            cm = code_tail_pat.search(pref)
            if not cm:
                continue
            tgt = alias_to_slug.get(cm.group("r_code"))
            if not tgt:
                continue
            for raw_c, norm_c in _extract_candidate_nums_raw(m.group("r_arts")):
                _add(tgt, raw_c, norm_c, m.start(), m.end(), explicit=True)

    if not forward_pat.search(norm_text):
        for m in _IMPLICIT_PREFIXED_RE.finditer(norm_text):
            tail = norm_text[m.end() : m.end() + 70]
            if _OTHER_TEXT_AFTER_RE.match(tail):
                continue
            raw_c = m.group("num").strip()
            norm_c = normalize_art_num(raw_c)
            if norm_c:
                _add(src_slug, raw_c, norm_c, m.start(), m.end(), explicit=False)

    return out


def _tarjan_scc(adj: dict[tuple[str, str], list[tuple[str, str]]]) -> list[list[tuple[str, str]]]:
    """Algorithme de Tarjan itératif pour composantes fortement connexes (|SCC| >= 2)."""
    index_counter = 0
    indices: dict[tuple[str, str], int] = {}
    lowlink: dict[tuple[str, str], int] = {}
    stack: list[tuple[str, str]] = []
    on_stack: set[tuple[str, str]] = set()
    sccs: list[list[tuple[str, str]]] = []

    for start_node in list(adj.keys()):
        if start_node in indices:
            continue
        call_stack: list[tuple[tuple[str, str], int]] = [(start_node, 0)]
        indices[start_node] = lowlink[start_node] = index_counter
        index_counter += 1
        stack.append(start_node)
        on_stack.add(start_node)

        while call_stack:
            v, ni = call_stack[-1]
            nbrs = adj.get(v, ())
            if ni < len(nbrs):
                call_stack[-1] = (v, ni + 1)
                w = nbrs[ni]
                if w not in indices:
                    indices[w] = lowlink[w] = index_counter
                    index_counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    call_stack.append((w, 0))
                elif w in on_stack:
                    if indices[w] < lowlink[v]:
                        lowlink[v] = indices[w]
            else:
                call_stack.pop()
                if call_stack:
                    parent = call_stack[-1][0]
                    if lowlink[v] < lowlink[parent]:
                        lowlink[parent] = lowlink[v]
                if lowlink[v] == indices[v]:
                    comp: list[tuple[str, str]] = []
                    while True:
                        w = stack.pop()
                        on_stack.remove(w)
                        comp.append(w)
                        if w == v:
                            break
                    if len(comp) >= 2:
                        sccs.append(comp)
    return sccs


def detect_circular_references(
    vigueur_articles: list[dict],
    *,
    forward_pat: re.Pattern,
    reverse_pat: re.Pattern,
    code_tail_pat: re.Pattern,
    alias_to_slug: dict[str, str],
    prefixed_codes: set[str],
) -> dict:
    """Construit le graphe des renvois actifs et détecte les cycles (notamment définitions circulaires)."""
    art_by_key: dict[tuple[str, str], dict] = {
        (a["code_slug"], a["norm_num"]): a for a in vigueur_articles
    }
    adj: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    edge_meta: dict[tuple[tuple[str, str], tuple[str, str]], dict] = {}
    total_edges = 0

    for a in vigueur_articles:
        src = (a["code_slug"], a["norm_num"])
        cites = _extract_article_citations(
            a,
            forward_pat=forward_pat,
            reverse_pat=reverse_pat,
            code_tail_pat=code_tail_pat,
            alias_to_slug=alias_to_slug,
            prefixed_codes=prefixed_codes,
        )
        for c in cites:
            tgt = (c["tgt_code"], c["tgt_norm"])
            if tgt not in art_by_key or tgt == src:
                continue
            adj[src].append(tgt)
            edge_meta[(src, tgt)] = c
            total_edges += 1

    sccs = _tarjan_scc(adj)
    sccs.sort(key=len, reverse=True)

    # 1. Cycles stricts de définition / calcul mutuel (A <-> B)
    strict_def_cycles: list[dict] = []
    # 2. Cycles courts de dépendance normative mutuelle (A <-> B où les deux se renvoient au sens/conditions)
    mutual_def_pairs: list[dict] = []
    # 3. Cycles inter-codes (A dans code 1 -> B dans code 2 -> A dans code 1)
    cross_code_2cycles: list[dict] = []
    seen_pairs: set[frozenset[tuple[str, str]]] = set()

    for src, nbrs in adj.items():
        for tgt in nbrs:
            if (tgt, src) not in edge_meta:
                continue
            pair = frozenset((src, tgt))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            e1 = edge_meta[(src, tgt)]
            e2 = edge_meta[(tgt, src)]
            a1 = art_by_key[src]
            a2 = art_by_key[tgt]
            rec = {
                "a_code": src[0],
                "a_art_id": a1["art_id"],
                "a_art_num": a1["num"],
                "b_code": tgt[0],
                "b_art_id": a2["art_id"],
                "b_art_num": a2["num"],
                "cross_code": src[0] != tgt[0],
                "a_to_b_snippet": e1["snippet"],
                "b_to_a_snippet": e2["snippet"],
                "a_def_strict": e1["is_def_strict"],
                "b_def_strict": e2["is_def_strict"],
                "a_def_broad": e1["is_def_broad"],
                "b_def_broad": e2["is_def_broad"],
            }
            if e1["is_def_strict"] and e2["is_def_strict"]:
                strict_def_cycles.append(rec)
            elif (e1["is_def_strict"] and e2["is_def_broad"]) or (e2["is_def_strict"] and e1["is_def_broad"]):
                mutual_def_pairs.append(rec)
            if src[0] != tgt[0] and (e1["is_def_broad"] and e2["is_def_broad"]):
                cross_code_2cycles.append(rec)

    # 4. Cycles stricts de définition de longueur 3 (A -> B -> C -> A)
    def_adj: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for (u, v), meta in edge_meta.items():
        if meta["is_def_strict"]:
            def_adj[u].append(v)
    def_sccs = _tarjan_scc(def_adj)
    def_3plus_cycles: list[dict] = []
    for comp in def_sccs:
        if len(comp) >= 3:
            def_3plus_cycles.append({
                "size": len(comp),
                "nodes": [
                    {
                        "code": k[0],
                        "art_id": art_by_key[k]["art_id"],
                        "art_num": art_by_key[k]["num"],
                    }
                    for k in comp[:10]
                ],
            })

    return {
        "stats": {
            "nodes_with_out_edges": len(adj),
            "total_active_edges": total_edges,
            "total_sccs": len(sccs),
            "largest_scc_size": len(sccs[0]) if sccs else 0,
            "total_mutual_pairs": len(seen_pairs),
            "strict_circular_definitions_2": len(strict_def_cycles),
            "mixed_circular_definitions_2": len(mutual_def_pairs),
            "strict_circular_definitions_3plus": len(def_3plus_cycles),
            "cross_code_mutual_dependencies": len(cross_code_2cycles),
        },
        "strict_def_cycles": strict_def_cycles,
        "mixed_def_cycles": mutual_def_pairs,
        "def_3plus_cycles": def_3plus_cycles,
        "cross_code_2cycles": cross_code_2cycles,
        "top_sccs": [
            {
                "size": len(c),
                "codes": Counter(k[0] for k in c).most_common(5),
                "sample_nodes": [f"{k[0]}:{art_by_key[k]['num']}" for k in c[:6]],
            }
            for c in sccs[:10]
        ],
    }


# ---------------------------------------------------------------------------
# MODULE 1B : « Dead code » législatif (dispositions temporaires expirées en VIGUEUR)
# ---------------------------------------------------------------------------

_MONTHS_PAT = (
    r"(?:janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre)"
)
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")

# Fin de validité temporelle explicite (ex: "jusqu'au 31 décembre 2019", "expirant le 30 juin 2021")
_EXPIRED_UNTIL_RE = re.compile(
    rf"(?:jusqu'au\s+(?:1er|\d{{1,2}})\s+{_MONTHS_PAT}\s+(?P<y1>19\d{{2}}|20\d{{2}})|"
    rf"jusqu'a\s+la\s+fin\s+de\s+l'annee\s+(?P<y2>19\d{{2}}|20\d{{2}})|"
    rf"expire(?:nt)?\s+le\s+(?:1er|\d{{1,2}})\s+{_MONTHS_PAT}\s+(?P<y3>19\d{{2}}|20\d{{2}})|"
    rf"applicable[es]?\s+jusqu'au\s+(?:1er|\d{{1,2}})\s+{_MONTHS_PAT}\s+(?P<y4>19\d{{2}}|20\d{{2}})|"
    rf"en\s+vigueur\s+jusqu'au\s+(?:1er|\d{{1,2}})\s+{_MONTHS_PAT}\s+(?P<y5>19\d{{2}}|20\d{{2}}))",
    re.IGNORECASE,
)

# Période bornée explicitement dans le passé ("pour les années 2014 à 2018", "au titre des exercices 2012 à 2016")
_EXPIRED_RANGE_RE = re.compile(
    r"\b(?:pour\s+les\s+annees|au\s+titre\s+des\s+annees|pour\s+la\s+periode|au\s+titre\s+de\s+la\s+periode|"
    r"entre\s+le\s+1er\s+janvier)\s+(?P<y_start>19\d{2}|20\d{2})\s*(?:a|et\s+le\s+31\s+decembre|et)\s+(?P<y_end>19\d{2}|20\d{2})\b",
    re.IGNORECASE,
)

# Expérimentation temporaire avec durée et date de début
_EXPIRED_EXPERIM_RE = re.compile(
    rf"a\s+titre\s+experimental[^.;]{{0,120}}?pour\s+une\s+duree\s+(?:de\s+|maximale\s+de\s+)?"
    rf"(?P<dur>un|deux|trois|quatre|cinq|six|[1-6])\s+ans?[^.;]{{0,80}}?"
    rf"a\s+compter\s+du\s+(?:1er|\d{{1,2}})\s+{_MONTHS_PAT}\s+(?P<y_start>19\d{{2}}|20\d{{2}})",
    re.IGNORECASE,
)
_WORD_TO_INT = {"un": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6}

# Exclusions strictes pour éviter les clauses de droits acquis / retraites / contrats anciens / rétroactivité / plafonds fiscaux historiques
_DEAD_CODE_EXCLUDE_RE = re.compile(
    r"(?:conclus?\s+(?:avant|entre|jusqu)|signes?\s+(?:avant|entre|jusqu)|"
    r"acquis(?:es)?\s+(?:avant|entre|jusqu)|nes?\s+(?:avant|entre|jusqu)|"
    r"ouverts?\s+(?:avant|entre|jusqu)|engages?\s+(?:avant|entre|jusqu)|"
    r"delivres?\s+(?:avant|entre|jusqu)|realises?\s+(?:avant|entre|jusqu)|"
    r"construits?\s+(?:avant|entre|jusqu)|acheves?\s+(?:avant|entre|jusqu)|"
    r"mis\s+en\s+service\s+(?:avant|entre|jusqu)|immatricules?\s+(?:avant|entre|jusqu)|"
    r"homologues?\s+(?:avant|entre|jusqu)|autorises?\s+(?:avant|entre|jusqu)|"
    r"accordes?\s+(?:avant|entre|jusqu)|emis(?:es)?\s+(?:avant|entre|jusqu)|"
    r"souscrits?\s+(?:avant|entre|jusqu)|verses?\s+(?:avant|entre|jusqu)|"
    r"pension|retraite|trimestres?\s+d'assurance|cotisations?\s+versees|"
    r"droits?\s+acquis|prescription|forclusion|conservation\s+des\s+donnees|"
    r"archive|historique|recensement|indice\s+des\s+prix|base\s+100|"
    r"en\s+vigueur\s+avant|dans\s+sa\s+redaction|redaction\s+anterieure|"
    r"amortissement|report\s+deficitaire|plus-value|cession\s+d'actifs|"
    r"credit\s+d'impot|reduction\s+d'impot|exoneration\s+pour\s+les\s+logements|"
    r"emprunt|obligations?\s+emises|titres?\s+acquis|baux\s+conclus|"
    r"permis\s+de\s+construire|garantie\s+de\s+l'etat|pret\s+a\s+taux\s+zero)",
    re.IGNORECASE,
)

# Indice positif que la clause régit la durée de vie de la mesure/dispositif lui-même
_MEASURE_SCOPE_RE = re.compile(
    r"(?:a\s+titre\s+experimental|a\s+titre\s+transitoire|par\s+derogation|"
    r"les\s+dispositions\s+(?:du\s+present|de\s+l'|des\s+)|le\s+present\s+(?:article|chapitre|titre|livre)|"
    r"est\s+applicable\s+jusqu'au|sont\s+applicables\s+jusqu'au|demeure(?:nt)?\s+applicable|"
    r"reste(?:nt)?\s+en\s+vigueur\s+jusqu'au|est\s+prolonge[es]?\s+jusqu'au|"
    r"est\s+proroge[es]?\s+jusqu'au|est\s+autorise[es]?\s+jusqu'au|"
    r"est\s+maintenu[es]?\s+jusqu'au|expire\s+le\s+|"
    r"au\s+plus\s+tard\s+le\s+(?:1er|\d{1,2})\s+" + _MONTHS_PAT + r"\s+(?:19|20)\d{2}\s*[.,]\s*(?:un\s+rapport|le\s+gouvernement|il\s+est\s+remis))",
    re.IGNORECASE,
)


def detect_expired_temporary_provisions(vigueur_articles: list[dict], max_expiry_year: int = 2023) -> list[dict]:
    """
    Détecte les articles encore en `VIGUEUR` dont le texte même prévoit une durée de vie
    temporaire ou expérimentale intégralement expirée (<= max_expiry_year) sans aucune date
    ultérieure dans l'article.
    """
    hits: list[dict] = []
    for a in vigueur_articles:
        txt = a.get("text") or ""
        if not txt or len(txt) < 40 or "annexe" in a["code_slug"] or a["num"].lower().startswith("annexe"):
            continue
        norm = strip_accents_lower(txt)

        # Trouver toutes les années mentionnées dans l'article
        years_all = [int(y) for y in _YEAR_RE.findall(norm)]
        if not years_all:
            continue
        max_year_in_art = max(years_all)
        if max_year_in_art > max_expiry_year:
            # L'article contient au moins une échéance/référence récente ou future -> on écarte
            continue

        kind = ""
        exp_year = 0
        match_span: tuple[int, int] | None = None

        # 1. Expérimentation avec durée et date de début
        m_exp = _EXPIRED_EXPERIM_RE.search(norm)
        if m_exp:
            dur_raw = m_exp.group("dur").lower()
            dur_n = _WORD_TO_INT.get(dur_raw, int(dur_raw) if dur_raw.isdigit() else 0)
            y0 = int(m_exp.group("y_start"))
            if dur_n > 0 and (y0 + dur_n) <= max_expiry_year:
                kind = "EXPIRED_EXPERIMENTATION"
                exp_year = y0 + dur_n
                match_span = m_exp.span()

        # 2. Dispositif explicitement borné "jusqu'au ... YYYY" avec marqueur de portée normative
        if not kind:
            m_unt = _EXPIRED_UNTIL_RE.search(norm)
            if m_unt:
                y_val = next(int(g) for g in m_unt.groups() if g is not None)
                if 1995 <= y_val <= max_expiry_year:
                    # Vérifier le contexte local (80 car. avant / 80 après)
                    s0, e0 = m_unt.span()
                    local_ctx = norm[max(0, s0 - 140) : min(len(norm), e0 + 140)]
                    if _MEASURE_SCOPE_RE.search(local_ctx) and not _DEAD_CODE_EXCLUDE_RE.search(local_ctx):
                        # Vérifier que l'article entier n'est pas un régime de droits acquis/contrats
                        if not _DEAD_CODE_EXCLUDE_RE.search(norm[:260]):
                            kind = "EXPIRED_TEMPORARY_RULE"
                            exp_year = y_val
                            match_span = (s0, e0)

        # 3. Rapport au Parlement à remettre au plus tard une date révolue (<= 2022) — proximité stricte (<140 car.)
        if not kind and "chaque annee" not in norm and "tous les" not in norm:
            m_rap = re.search(
                rf"(?:(?:un\s+rapport\s+(?:au\s+parlement|remis\s+au\s+parlement)[^.;]{{0,120}}?"
                rf"(?:avant\s+le|au\s+plus\s+tard\s+le)\s+(?:1er|\d{{1,2}})\s+{_MONTHS_PAT}\s+(?P<yr1>19\d{{2}}|20\d{{2}}))|"
                rf"(?:(?:avant\s+le|au\s+plus\s+tard\s+le)\s+(?:1er|\d{{1,2}})\s+{_MONTHS_PAT}\s+(?P<yr2>19\d{{2}}|20\d{{2}})"
                rf"[^.;]{{0,110}}?(?:le\s+gouvernement\s+(?:remet|elabore|presente)|rapport\s+(?:au|remis\s+au)\s+parlement)))",
                norm,
            )
            if m_rap:
                y_val = int(m_rap.group("yr1") or m_rap.group("yr2"))
                if 1995 <= y_val <= min(max_expiry_year, 2022):
                    kind = "EXPIRED_PARLIAMENT_REPORT"
                    exp_year = y_val
                    match_span = m_rap.span()

        if kind and match_span:
            s0, e0 = match_span
            # Exclure les phrases qui évoquent une simple date de début/fin d'une loi citée
            hits.append({
                "kind": kind,
                "code_slug": a["code_slug"],
                "art_id": a["art_id"],
                "art_num": a["num"],
                "date_debut": a.get("date_debut", ""),
                "expired_year": exp_year,
                "years_overdue": 2026 - exp_year,
                "match": txt[s0:e0].strip(),
                "snippet": txt[max(0, s0 - 90) : min(len(txt), e0 + 130)].strip(),
            })

    hits.sort(key=lambda x: (x["expired_year"], x["code_slug"], x["art_num"]))
    return hits


# ---------------------------------------------------------------------------
# EXTRACTION STREAMING UNIQUE (Modules 2 & 3 : upcoming + git blame)
# ---------------------------------------------------------------------------

_CID_BYTES_RE = re.compile(rb'cid="(LEGITEXT\d+)"')
_ETAT_BYTES_RE = re.compile(rb"<ETAT>([^<]+)</ETAT>")
_NUM_BYTES_RE = re.compile(rb"<NUM>([^<]+)</NUM>")

_BLAME_PRIORITY = {
    "ABROGE": 1,
    "ABROGATION": 1,
    "ANNULE": 2,
    "ANNULATION": 2,
    "PERIME": 2,
    "TRANSFERE": 3,
    "TRANSFERT": 3,
    "DISJOINT": 3,
}


def _extract_blame_from_root(root: ET.Element, date_fin: str) -> dict:
    """Extrait l'acte juridique responsable de l'abrogation/transfert depuis `<LIENS>`."""
    candidates: list[tuple[int, int, dict]] = []
    for lien in root.findall(".//LIENS/LIEN"):
        t = (lien.attrib.get("typelien") or "").strip().upper()
        if t not in _BLAME_PRIORITY:
            continue
        sens = (lien.attrib.get("sens") or "").strip().lower()
        # Sur un article abrogé, l'acte abrogateur est typiquement typelien="ABROGE" sens="cible"
        # ou typelien="ABROGATION" sens="source"
        if t == "ABROGE" and sens == "source":
            continue
        if t == "TRANSFERE" and sens == "source":
            continue
        dsign = (lien.attrib.get("datesignatexte") or "").strip()
        numt = (lien.attrib.get("numtexte") or "").strip()
        nature = (lien.attrib.get("naturetexte") or "").strip().upper()
        cidt = (lien.attrib.get("cidtexte") or "").strip()
        label = " ".join((lien.text or "").split())
        if not label and not numt:
            continue
        # Proximité temporelle avec date_fin
        dist = 99999
        if dsign and date_fin and len(dsign) >= 4 and len(date_fin) >= 4:
            try:
                dist = abs(int(date_fin[:4]) - int(dsign[:4]))
            except ValueError:
                pass
        if not nature and label:
            low = label.lower()
            if low.startswith("loi"):
                nature = "LOI"
            elif low.startswith("ordonnance"):
                nature = "ORDONNANCE"
            elif low.startswith("décret") or low.startswith("decret"):
                nature = "DECRET"
            elif low.startswith("arrêté") or low.startswith("arrete"):
                nature = "ARRETE"
        candidates.append((
            _BLAME_PRIORITY[t],
            dist,
            {
                "typelien": t,
                "sens": sens,
                "nature": nature,
                "numtexte": numt,
                "datesignatexte": dsign,
                "cidtexte": cidt,
                "label": label[:180],
            },
        ))
    if not candidates:
        return {}
    candidates.sort(key=lambda x: (x[0], x[1]))
    return candidates[0][2]


def _parse_text_paragraphs(root: ET.Element) -> tuple[str, list[str]]:
    cont_el = root.find(".//BLOC_TEXTUEL/CONTENU")
    if cont_el is None:
        return "", []
    raw_inner = ET.tostring(cont_el, encoding="unicode")
    chunks = re.split(r"</p>|<br\s*/?>", raw_inner, flags=re.IGNORECASE)
    paragraphs = [
        " ".join(html.unescape(_TAG_RE.sub(" ", c)).split())
        for c in chunks
    ]
    paragraphs = [p for p in paragraphs if p]
    return " ".join(paragraphs), paragraphs


def extract_temporal_cache_from_tar(
    tar_path: Path,
    dead_targets: set[tuple[str, str]],
    out_cache: Path = TEMPORAL_CACHE_PATH,
) -> dict:
    """
    Passe streaming unique optimisée (pré-filtre octets avant XML parse) sur `Freemium_legi_global_*.tar.gz` :
      - Tous les articles `VIGUEUR_DIFF` (entrées en vigueur futures)
      - Tous les articles `ABROGE_DIFF` (abrogations programmées futures)
      - Métadonnées `git blame` (`<LIENS>`) de chaque article mort présent dans `dead_targets`
      - Index complet des numéros `DEAD_STATES` (pour vérifier si un `VIGUEUR_DIFF` pointe sur un mort)
    """
    lid_to_slug = {meta["legitext_id"]: slug for slug, meta in CODES.items()}
    lid_bytes_to_slug = {k.encode("ascii"): v for k, v in lid_to_slug.items()}

    vigueur_diff: list[dict] = []
    abroge_diff: list[dict] = []
    dead_blame: dict[str, dict] = {}  # key = f"{slug}::{norm_num}"
    dead_all: dict[str, dict[str, list[str]]] = defaultdict(dict)  # slug -> norm -> [etat, date_fin]

    t0 = time.time()
    scanned = 0
    xml_parsed = 0

    with tarfile.open(tar_path, "r|gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = member.name
            if not (name.endswith(".xml") and "LEGIARTI" in name and "code_en_vigueur" in name):
                continue
            f = tar.extractfile(member)
            if f is None:
                continue
            raw = f.read()
            scanned += 1
            if scanned % 150_000 == 0:
                print(
                    f"  [TEMPORAL] {scanned:,} XML lus ({xml_parsed:,} parsés, "
                    f"{len(vigueur_diff):,} VIGUEUR_DIFF, {len(abroge_diff):,} ABROGE_DIFF, "
                    f"{len(dead_blame):,} blames) — {time.time() - t0:.1f}s",
                    flush=True,
                )

            m_etat = _ETAT_BYTES_RE.search(raw)
            if not m_etat:
                continue
            etat = m_etat.group(1).decode("ascii", errors="ignore").strip().upper()

            if etat not in ("VIGUEUR_DIFF", "ABROGE_DIFF") and etat not in DEAD_STATES:
                continue

            m_cid = _CID_BYTES_RE.search(raw)
            if not m_cid:
                continue
            slug = lid_bytes_to_slug.get(m_cid.group(1))
            if not slug:
                continue

            m_num = _NUM_BYTES_RE.search(raw)
            if not m_num:
                continue
            num_raw = m_num.group(1).decode("utf-8", errors="ignore").strip()
            norm_num = normalize_art_num(num_raw)
            if not norm_num:
                continue

            # Pour les articles morts hors de `dead_targets`, pas besoin de parser tout le XML !
            if etat in DEAD_STATES and (slug, norm_num) not in dead_targets:
                m_df = re.search(rb"<DATE_FIN>([^<]+)</DATE_FIN>", raw)
                date_fin = m_df.group(1).decode("ascii", errors="ignore").strip() if m_df else ""
                prev = dead_all[slug].get(norm_num)
                if prev is None or date_fin > prev[1]:
                    dead_all[slug][norm_num] = [etat, date_fin]
                continue

            # Parsing XML complet uniquement pour VIGUEUR_DIFF, ABROGE_DIFF et dead_targets (~1 % des fichiers !)
            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                continue
            xml_parsed += 1

            art_id = (root.findtext(".//META_COMMUN/ID") or "").strip()
            date_debut = (root.findtext(".//META_ARTICLE/DATE_DEBUT") or "").strip()
            date_fin = (root.findtext(".//META_ARTICLE/DATE_FIN") or "").strip()

            if etat == "VIGUEUR_DIFF":
                text, paragraphs = _parse_text_paragraphs(root)
                # Chercher l'acte créateur/modificateur
                src_act = ""
                for lien in root.findall(".//LIENS/LIEN"):
                    tl = (lien.attrib.get("typelien") or "").upper()
                    if tl in ("MODIFICATION", "CREATION", "MODIFIE", "CREE"):
                        lbl = " ".join((lien.text or "").split())
                        if lbl:
                            src_act = lbl[:180]
                            break
                vigueur_diff.append({
                    "code_slug": slug,
                    "art_id": art_id,
                    "num": num_raw,
                    "norm_num": norm_num,
                    "date_debut": date_debut,
                    "date_fin": date_fin,
                    "source_act": src_act,
                    "text": text,
                    "paragraphs": paragraphs,
                })
            elif etat == "ABROGE_DIFF":
                blame = _extract_blame_from_root(root, date_fin)
                abroge_diff.append({
                    "code_slug": slug,
                    "art_id": art_id,
                    "num": num_raw,
                    "norm_num": norm_num,
                    "date_debut": date_debut,
                    "date_fin": date_fin,
                    "blame": blame,
                })
            elif etat in DEAD_STATES:
                prev_all = dead_all[slug].get(norm_num)
                if prev_all is None or date_fin > prev_all[1]:
                    dead_all[slug][norm_num] = [etat, date_fin]

                bkey = f"{slug}::{norm_num}"
                blame = _extract_blame_from_root(root, date_fin)
                prev_b = dead_blame.get(bkey)
                if prev_b is None or date_fin > prev_b.get("date_fin", "") or (
                    date_fin == prev_b.get("date_fin", "") and blame and not prev_b.get("blame")
                ):
                    dead_blame[bkey] = {
                        "code_slug": slug,
                        "art_id": art_id,
                        "num": num_raw,
                        "norm_num": norm_num,
                        "etat": etat,
                        "date_debut": date_debut,
                        "date_fin": date_fin,
                        "blame": blame,
                    }

    cache_obj = {
        "snapshot_date": SNAPSHOT_DATE,
        "scanned_xml": scanned,
        "xml_parsed": xml_parsed,
        "vigueur_diff": vigueur_diff,
        "abroge_diff": abroge_diff,
        "dead_blame": dead_blame,
        "dead_all": {k: dict(v) for k, v in dead_all.items()},
    }
    out_cache.parent.mkdir(parents=True, exist_ok=True)
    out_cache.write_text(json.dumps(cache_obj, ensure_ascii=False), encoding="utf-8")
    print(
        f"[TEMPORAL] Terminé en {time.time() - t0:.1f}s -> {out_cache.name} | "
        f"VIGUEUR_DIFF={len(vigueur_diff):,} | ABROGE_DIFF={len(abroge_diff):,} | "
        f"dead_blame={len(dead_blame):,}",
        flush=True,
    )
    return cache_obj


# ---------------------------------------------------------------------------
# MODULE 2 : Audit préventif `upcoming` (`VIGUEUR_DIFF` & `ABROGE_DIFF`)
# ---------------------------------------------------------------------------

def run_upcoming_audit(
    vigueur_articles: list[dict],
    temporal_cache: dict,
    *,
    forward_pat: re.Pattern,
    reverse_pat: re.Pattern,
    code_tail_pat: re.Pattern,
    alias_to_slug: dict[str, str],
    prefixed_codes: set[str],
) -> dict:
    vigueur_diff = temporal_cache.get("vigueur_diff", [])
    abroge_diff = temporal_cache.get("abroge_diff", [])
    dead_all = temporal_cache.get("dead_all", {})

    vigueur_keys: set[tuple[str, str]] = {(a["code_slug"], a["norm_num"]) for a in vigueur_articles}
    vdiff_keys: set[tuple[str, str]] = {(a["code_slug"], a["norm_num"]) for a in vigueur_diff}
    adiff_by_key: dict[tuple[str, str], dict] = {}
    for a in abroge_diff:
        k = (a["code_slug"], a["norm_num"])
        # Ne garder que les vraies abrogations futures (pas remplacées par un VIGUEUR_DIFF du même numéro)
        if k in vdiff_keys:
            continue
        df = a.get("date_fin", "")
        if df and df < "2999-01-01":
            prev = adiff_by_key.get(k)
            if prev is None or df < prev.get("date_fin", "9999"):
                adiff_by_key[k] = a

    # 2A. Bombes à retardement : articles VIGUEUR citant un ABROGE_DIFF sans mise à jour VIGUEUR_DIFF
    upcoming_breaks: list[dict] = []
    seen_breaks: set[tuple[str, str, str]] = set()
    for a in vigueur_articles:
        src_key = (a["code_slug"], a["norm_num"])
        # Si l'article source a lui-même un VIGUEUR_DIFF ou un ABROGE_DIFF programmé, il est déjà pris en charge !
        if src_key in vdiff_keys or src_key in adiff_by_key:
            continue
        cites = _extract_article_citations(
            a,
            forward_pat=forward_pat,
            reverse_pat=reverse_pat,
            code_tail_pat=code_tail_pat,
            alias_to_slug=alias_to_slug,
            prefixed_codes=prefixed_codes,
        )
        for c in cites:
            tk = (c["tgt_code"], c["tgt_norm"])
            if tk not in adiff_by_key:
                continue
            dk = (a["art_id"], tk[0], tk[1])
            if dk in seen_breaks:
                continue
            seen_breaks.add(dk)
            tgt = adiff_by_key[tk]
            is_future_orphan_decree = (
                is_regulatory_num(a["norm_num"])
                and is_legislative_num(tk[1])
                and a["code_slug"] == tk[0]
            )
            upcoming_breaks.append({
                "kind": "UPCOMING_ORPHAN_DECREE" if is_future_orphan_decree else "UPCOMING_LINK_BREAK",
                "src_code": a["code_slug"],
                "src_art_id": a["art_id"],
                "src_art_num": a["num"],
                "tgt_code": tk[0],
                "tgt_art_id": tgt["art_id"],
                "tgt_art_num": tgt["num"],
                "break_date": tgt["date_fin"],
                "abrogating_act": (tgt.get("blame") or {}).get("label", ""),
                "explicit": c["explicit"],
                "snippet": c["snippet"],
            })
    upcoming_breaks.sort(key=lambda x: (x["break_date"], x["src_code"], x["src_art_num"]))

    # 2B. Articles VIGUEUR_DIFF (futurs) contenant déjà un lien mort ou un défaut qualité
    vdiff_broken_refs: list[dict] = []
    vdiff_quality_faults: list[dict] = []
    seen_vd_ref: set[tuple[str, str, str]] = set()

    for a in vigueur_diff:
        txt = a.get("text") or ""
        if not txt or "annexe" in a["code_slug"] or a["num"].lower().startswith("annexe"):
            continue
        norm = strip_accents_lower(txt)

        # Liens morts déjà présents dans le futur texte
        cites = _extract_article_citations(
            a,
            forward_pat=forward_pat,
            reverse_pat=reverse_pat,
            code_tail_pat=code_tail_pat,
            alias_to_slug=alias_to_slug,
            prefixed_codes=prefixed_codes,
        )
        for c in cites:
            tk = (c["tgt_code"], c["tgt_norm"])
            if tk in vigueur_keys or tk in vdiff_keys:
                continue
            dead_info = dead_all.get(tk[0], {}).get(tk[1])
            if not dead_info:
                continue
            dk = (a["art_id"], tk[0], tk[1])
            if dk in seen_vd_ref:
                continue
            seen_vd_ref.add(dk)
            vdiff_broken_refs.append({
                "kind": "UPCOMING_VIGUEUR_DIFF_BROKEN_REF",
                "src_code": a["code_slug"],
                "src_art_id": a["art_id"],
                "src_art_num": a["num"],
                "date_debut": a.get("date_debut", ""),
                "source_act": a.get("source_act", ""),
                "tgt_code": tk[0],
                "tgt_art_num": c["tgt_raw"],
                "tgt_etat": dead_info[0],
                "tgt_date_fin": dead_info[1],
                "snippet": c["snippet"],
            })

        # Défauts qualité (institutions disparues, mots doublés, guillemets déséquilibrés)
        for inst_key, inst_label, inst_pat in DEFUNCT_INSTITUTIONS:
            m = inst_pat.search(norm)
            if m and not _HISTORICAL_CTX_RE.search(norm[max(0, m.start() - 80) : min(len(norm), m.end() + 80)]):
                vdiff_quality_faults.append({
                    "kind": f"UPCOMING_DEFUNCT_{inst_key}",
                    "code_slug": a["code_slug"],
                    "art_id": a["art_id"],
                    "art_num": a["num"],
                    "date_debut": a.get("date_debut", ""),
                    "source_act": a.get("source_act", ""),
                    "detail": f"Institution supprimée dans un texte futur : {inst_label}",
                    "snippet": txt[max(0, m.start() - 50) : min(len(txt), m.end() + 80)].strip(),
                })
                break

        md = _DUP_WORD_RE.search(txt)
        if md:
            ctx_dup = txt[max(0, md.start() - 40) : min(len(txt), md.end() + 40)]
            if not re.search(r"«[^»]*»|\"[^\"]*\"", ctx_dup):
                vdiff_quality_faults.append({
                    "kind": "UPCOMING_DUPLICATE_WORD",
                    "code_slug": a["code_slug"],
                    "art_id": a["art_id"],
                    "art_num": a["num"],
                    "date_debut": a.get("date_debut", ""),
                    "source_act": a.get("source_act", ""),
                    "detail": f"Mot doublé dans un texte futur : « {md.group(0)} »",
                    "snippet": ctx_dup.strip(),
                })

        n_open = txt.count("«")
        n_close = txt.count("»")
        if n_open != n_close and (n_open + n_close) <= 20:
            vdiff_quality_faults.append({
                "kind": "UPCOMING_UNBALANCED_GUILLEMETS",
                "code_slug": a["code_slug"],
                "art_id": a["art_id"],
                "art_num": a["num"],
                "date_debut": a.get("date_debut", ""),
                "source_act": a.get("source_act", ""),
                "detail": f"Guillemets déséquilibrés dans un texte futur ({n_open} « vs {n_close} »)",
                "snippet": txt[:180],
            })

    return {
        "stats": {
            "vigueur_diff_scanned": len(vigueur_diff),
            "abroge_diff_scanned": len(abroge_diff),
            "abroge_diff_unreplaced": len(adiff_by_key),
            "upcoming_link_breaks": len(upcoming_breaks),
            "upcoming_orphan_decrees": sum(1 for x in upcoming_breaks if x["kind"] == "UPCOMING_ORPHAN_DECREE"),
            "upcoming_vdiff_broken_refs": len(vdiff_broken_refs),
            "upcoming_vdiff_quality_faults": len(vdiff_quality_faults),
        },
        "upcoming_breaks": upcoming_breaks,
        "vdiff_broken_refs": vdiff_broken_refs,
        "vdiff_quality_faults": vdiff_quality_faults,
    }


# ---------------------------------------------------------------------------
# MODULE 3 : Archéologie / `git blame` législatif des bugs existants
# ---------------------------------------------------------------------------

_ACT_LABEL_NUM_RE = re.compile(
    r"\b(LOI\s+ORGANIQUE|LOI|ORDONNANCE|D[EÉ]CRET|ARR[EÊ]T[EÉ])\s+(?:n°\s*)?(\d{2,4}-\d+)\b",
    re.IGNORECASE,
)


def _normalize_act_key(blame: dict) -> str:
    """Normalise un acte abrogateur pour regrouper tous les renvois cassés par le même texte."""
    if not blame:
        return ""
    nature = (blame.get("nature") or "").upper()
    num = (blame.get("numtexte") or "").strip()
    ds = (blame.get("datesignatexte") or "").strip()
    if ds.startswith("2999"):
        ds = ""
    lbl = blame.get("label", "")
    if (not nature or not num or nature == "RAPPORT") and lbl:
        m = _ACT_LABEL_NUM_RE.search(lbl)
        if m:
            nature = strip_accents_lower(m.group(1)).upper().replace(" ", "_")
            num = m.group(2)
    if not ds and lbl:
        my = re.search(r"\b(19\d{2}|20\d{2})\b", lbl)
        if my:
            ds = my.group(1)
    if not ds and num and re.match(r"^(?:19|20)\d{2}-", num):
        ds = num[:4]
    if nature and num:
        return f"{nature} n° {num}" + (f" ({ds[:4]})" if len(ds) >= 4 else "")
    if " - art." in lbl:
        return lbl.split(" - art.")[0].strip()
    return lbl[:80]


def run_git_blame_archaeology(linter_report: dict, temporal_cache: dict) -> dict:
    dead_blame = temporal_cache.get("dead_blame", {})
    snap_dt = date.fromisoformat(SNAPSHOT_DATE)

    dangling = linter_report.get("dangling_ref_abroge", [])
    orphans = linter_report.get("orphan_decrees", [])
    orphan_keys = {(x["src_art_id"], x["tgt_code"], x["tgt_norm"]) for x in orphans}

    enriched_rows: list[dict] = []
    by_year: Counter[str] = Counter()
    by_nature: Counter[str] = Counter()
    by_act: Counter[str] = Counter()
    act_meta: dict[str, dict] = {}
    ages_years: list[float] = []
    attributed_count = 0

    for x in dangling:
        bkey = f"{x['tgt_code']}::{x['tgt_norm']}"
        binfo = dead_blame.get(bkey, {})
        blame = binfo.get("blame") or {}
        df = x.get("tgt_date_fin") or binfo.get("date_fin") or ""

        age_y: float | None = None
        if df and len(df) >= 10 and not df.startswith("2999"):
            try:
                d_fin = date.fromisoformat(df[:10])
                age_y = round(max(0.0, (snap_dt - d_fin).days / 365.25), 2)
                ages_years.append(age_y)
                by_year[df[:4]] += 1
            except ValueError:
                pass

        act_key = _normalize_act_key(blame)
        if act_key:
            attributed_count += 1
            by_act[act_key] += 1
            nat = blame.get("nature") or "AUTRE"
            if nat == "RAPPORT" or nat == "AUTRE":
                for cand_nat in ("LOI_ORGANIQUE", "ORDONNANCE", "DECRET", "LOI", "ARRETE"):
                    if act_key.startswith(cand_nat + " "):
                        nat = cand_nat
                        break
            by_nature[nat] += 1
            if act_key not in act_meta:
                act_meta[act_key] = {
                    "act_key": act_key,
                    "nature": nat,
                    "numtexte": blame.get("numtexte", ""),
                    "date": blame.get("datesignatexte", ""),
                    "cidtexte": blame.get("cidtexte", ""),
                    "sample_label": blame.get("label", ""),
                    "codes_impacted": set(),
                    "orphan_decrees": 0,
                }
            act_meta[act_key]["codes_impacted"].add(x["src_code"])
            if (x["src_art_id"], x["tgt_code"], x["tgt_norm"]) in orphan_keys:
                act_meta[act_key]["orphan_decrees"] += 1

        enriched_rows.append({
            "src_code": x["src_code"],
            "src_art_id": x["src_art_id"],
            "src_art_num": x["src_art_num"],
            "tgt_code": x["tgt_code"],
            "tgt_art_id": binfo.get("art_id", ""),
            "tgt_art_num": x["tgt_art_num"],
            "tgt_norm": x["tgt_norm"],
            "tgt_etat": x.get("tgt_etat", ""),
            "tgt_date_fin": df,
            "age_years": age_y,
            "is_orphan_decree": (x["src_art_id"], x["tgt_code"], x["tgt_norm"]) in orphan_keys,
            "blame_act": act_key,
            "blame_label": blame.get("label", ""),
            "blame_nature": blame.get("nature", ""),
            "blame_date": blame.get("datesignatexte", ""),
        })

    ages_sorted = sorted(ages_years)
    mean_age = round(sum(ages_sorted) / len(ages_sorted), 2) if ages_sorted else 0.0
    median_age = round(ages_sorted[len(ages_sorted) // 2], 2) if ages_sorted else 0.0

    top_offending_acts = []
    for act_key, cnt in by_act.most_common(25):
        m = act_meta[act_key]
        top_offending_acts.append({
            "act_key": act_key,
            "broken_links_created": cnt,
            "orphan_decrees_created": m["orphan_decrees"],
            "codes_impacted_count": len(m["codes_impacted"]),
            "nature": m["nature"],
            "date": m["date"],
            "cidtexte": m["cidtexte"],
            "sample_label": m["sample_label"],
        })

    oldest_bugs = sorted(
        [r for r in enriched_rows if r["age_years"] is not None and r["tgt_date_fin"] >= "1950-01-01"],
        key=lambda r: -r["age_years"],
    )[:30]

    # Distribution chronologique triée par année
    timeline = sorted(by_year.items(), key=lambda kv: kv[0])

    # Dictionnaire léger par clé (src_art_id, tgt_code, tgt_norm) pour enrichir le dashboard linter
    blame_lookup = {
        f"{r['src_art_id']}|{r['tgt_code']}|{r['tgt_norm']}": {
            "act": r["blame_act"],
            "label": r["blame_label"],
            "age": r["age_years"],
            "tgt_id": r["tgt_art_id"],
        }
        for r in enriched_rows
        if r["blame_act"] or r["age_years"] is not None
    }

    return {
        "stats": {
            "total_broken_refs_analyzed": len(dangling),
            "attributed_to_exact_act": attributed_count,
            "attribution_rate_pct": round(100.0 * attributed_count / max(len(dangling), 1), 1),
            "distinct_offending_acts": len(by_act),
            "mean_bug_age_years": mean_age,
            "median_bug_age_years": median_age,
            "bugs_older_than_10y": sum(1 for a in ages_sorted if a >= 10.0),
            "bugs_older_than_5y": sum(1 for a in ages_sorted if a >= 5.0),
            "by_nature": dict(by_nature.most_common()),
        },
        "top_offending_acts": top_offending_acts,
        "timeline_by_year": timeline,
        "oldest_bugs": oldest_bugs,
        "blame_lookup": blame_lookup,
    }


# ---------------------------------------------------------------------------
# Orchestration CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit avancé LEGI : cycles, dead code, upcoming, git blame (0 €).")
    parser.add_argument("--from-cache-only", action="store_true", help="Exécute uniquement le Module 1 (cycles + dead code) sur le cache VIGUEUR.")
    parser.add_argument("--full", action="store_true", help="Effectue la passe tar.gz pour créer le cache temporel + exécute les 3 modules.")
    parser.add_argument("--recompute-from-caches", action="store_true", help="Exécute les 3 modules depuis les caches locaux.")
    parser.add_argument("--tar", type=Path, default=DEFAULT_TAR_PATH)
    parser.add_argument("--output", type=Path, default=ADVANCED_REPORT_PATH)
    args = parser.parse_args(argv)

    t0 = time.time()
    print(f"[ADV-AUDIT] Chargement de {VIGUEUR_CACHE_PATH.name}...", flush=True)
    vigueur_articles = json.loads(VIGUEUR_CACHE_PATH.read_text(encoding="utf-8"))
    all_slugs = {a["code_slug"] for a in vigueur_articles}
    (forward_pat, reverse_pat, code_tail_pat), alias_to_slug = build_code_alias_matcher(all_slugs)
    nums_by_code: dict[str, set[str]] = defaultdict(set)
    for a in vigueur_articles:
        nums_by_code[a["code_slug"]].add(a["norm_num"])
    prefixed_codes = {
        sl for sl, nums in nums_by_code.items()
        if nums and sum(1 for x in nums if re.match(r"^(?:LO|L|R|D|A)\d", x)) / len(nums) > 0.70
    }

    print("[ADV-AUDIT] Module 1A : détection des cycles de renvois (Tarjan SCC)...", flush=True)
    cycles_res = detect_circular_references(
        vigueur_articles,
        forward_pat=forward_pat,
        reverse_pat=reverse_pat,
        code_tail_pat=code_tail_pat,
        alias_to_slug=alias_to_slug,
        prefixed_codes=prefixed_codes,
    )
    print(f"  -> {cycles_res['stats']}", flush=True)

    print("[ADV-AUDIT] Module 1B : détection du dead code législatif (dispositions expirées <= 2023)...", flush=True)
    expired_hits = detect_expired_temporary_provisions(vigueur_articles, max_expiry_year=2023)
    print(f"  -> {len(expired_hits)} dispositions temporaires/expérimentales expirées détectées ({Counter(x['kind'] for x in expired_hits)})", flush=True)

    result: dict = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "snapshot_date": SNAPSHOT_DATE,
        "module1_cycles": cycles_res,
        "module1_dead_code": {
            "count": len(expired_hits),
            "by_kind": dict(Counter(x["kind"] for x in expired_hits)),
            "by_code": Counter(x["code_slug"] for x in expired_hits).most_common(15),
            "items": expired_hits,
        },
    }

    if not args.from_cache_only:
        linter_report = json.loads(LINTER_REPORT_PATH.read_text(encoding="utf-8"))
        dead_targets = {
            (x["tgt_code"], x["tgt_norm"])
            for x in linter_report.get("dangling_ref_abroge", [])
        } | {
            (x["tgt_code"], x["tgt_norm"])
            for x in linter_report.get("orphan_decrees", [])
        }

        if args.full or not TEMPORAL_CACHE_PATH.exists():
            print(f"[ADV-AUDIT] Extraction streaming unique sur {args.tar.name} ({len(dead_targets):,} cibles mortes à blâmer)...", flush=True)
            temporal_cache = extract_temporal_cache_from_tar(args.tar, dead_targets, TEMPORAL_CACHE_PATH)
        else:
            print(f"[ADV-AUDIT] Chargement du cache temporel {TEMPORAL_CACHE_PATH.name}...", flush=True)
            temporal_cache = json.loads(TEMPORAL_CACHE_PATH.read_text(encoding="utf-8"))

        print("[ADV-AUDIT] Module 2 : audit préventif `upcoming` (VIGUEUR_DIFF & ABROGE_DIFF)...", flush=True)
        upcoming_res = run_upcoming_audit(
            vigueur_articles,
            temporal_cache,
            forward_pat=forward_pat,
            reverse_pat=reverse_pat,
            code_tail_pat=code_tail_pat,
            alias_to_slug=alias_to_slug,
            prefixed_codes=prefixed_codes,
        )
        print(f"  -> {upcoming_res['stats']}", flush=True)

        print("[ADV-AUDIT] Module 3 : archéologie `git blame` des 2 391 pointeurs morts...", flush=True)
        blame_res = run_git_blame_archaeology(linter_report, temporal_cache)
        print(f"  -> {blame_res['stats']}", flush=True)

        result["module2_upcoming"] = upcoming_res
        result["module3_git_blame"] = blame_res

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ADV-AUDIT] Rapport sauvegardé en {time.time() - t0:.1f}s -> {args.output}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
