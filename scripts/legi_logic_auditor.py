#!/usr/bin/env python3
"""
Auditeur formel de contradictions logiques du droit français (Étage 2 — approche Lexifina).

Architecture en 3 étages pour minimiser le coût API et viser ~0 faux positif :
  1. Mining déterministe (0 €) : extrait les paires couplées à fort potentiel de contradiction
     (paires loi L. <-> décret R./D./A. et paires L. <-> L. liées par citation avec délais
     en chiffres ou en toutes lettres, montants en euros, pourcentages ou seuils divergents).
  2. Compilation formelle + Solveur symbolique exact (`SymPy`) :
     - Le LLM (Claude Haiku/Sonnet) compile chaque paire en contraintes mathématiques (inégalités
       linéaires `x <= 30`, `x >= 60`, `x == 15`) et/ou booléennes (`obligatoire`, `~obligatoire`).
     - `verify_formal_unsat()` exécute RÉELLEMENT ces contraintes dans SymPy (`reduce_rational_inequalities`
       + `satisfiable` SAT) : toute paire compatible (`SAT`, ex. décret fixant 30j sous un plafond légal
       de 60j) ou comportant une exception explicite est rejetée automatiquement !
  3. Contre-vérification adversariale (« Avocat sceptique » sur Claude Opus 5.5) :
     - Seules les alertes prouvées `UNSAT` par SymPy sont soumises à un second juge chargé de
       tenter de RÉFUTER la contradiction (champ distinct, étape procédurale différente, lex specialis).
     - Seules les contradictions résistant à cette contre-expertise sont marquées `CONFIRME`.
"""
from __future__ import annotations
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import sys
import threading
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv
from sympy import Symbol, And, Not, Eq, Lt, Le, Gt, Ge, Ne
from sympy.logic.inference import satisfiable
from sympy.solvers.inequalities import reduce_rational_inequalities

from pipeline.codes import CODES
from pipeline.config import resolve_model
from pipeline.extractor import _legitext_folder, parse_article_xml
from pipeline.providers import BatchItem, make_provider

load_dotenv(PROJECT_ROOT / ".env")

# --- 1. Extracteur légistique français (nombres en toutes lettres + chiffres) ---
FR_NUMS = {
    "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6,
    "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "onze": 11, "douze": 12,
    "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16, "dix-sept": 17,
    "dix-huit": 18, "dix-neuf": 19, "vingt": 20, "vingt-quatre": 24, "vingt-cinq": 25,
    "trente": 30, "quarante": 40, "quarante-cinq": 45, "quarante-huit": 48,
    "cinquante": 50, "soixante": 60, "soixante-douze": 72, "quatre-vingts": 80,
    "quatre-vingt-dix": 90, "cent": 100, "cent vingt": 120,
}
_NUM_TOK = r"(?:\d+(?:[.,]\d+)?|" + "|".join(sorted(FR_NUMS.keys(), key=len, reverse=True)) + r")"

_DELAI_RE = re.compile(
    rf"\b(?:d[eé]lai\s+(?:de\s+|d'|maximal\s+de\s+|minimal\s+de\s+|maximum\s+de\s+|minimum\s+de\s+)?|"
    rf"dans\s+(?:un\s+d[eé]lai\s+de\s+|les\s+)|au\s+plus\s+tard\s+|au\s+moins\s+|d'au\s+moins\s+|"
    rf"sup[eé]rieur[e]?\s+[aà]\s+|inf[eé]rieur[e]?\s+[aà]\s+|exc[eé]dant\s+)"
    rf"({_NUM_TOK})\s*(jours?\s*ouvr[eé]s?|jours?\s*ouvrables?|jours?\s*francs?|jours?|semaines?|mois|ans?|ann[eé]es?|heures?)\b",
    re.IGNORECASE,
)
_EUROS_RE = re.compile(r"\b(\d[\d\s]{0,12}(?:[.,]\d+)?)\s*(?:euros?|€)\b", re.IGNORECASE)
_PCT_RE = re.compile(rf"\b({_NUM_TOK})\s*(?:%|pour\s*cent)\b", re.IGNORECASE)
_SEUIL_RE = re.compile(rf"\b({_NUM_TOK})\s*(salari[eé]s?|habitants?|m[eè]tres?\s*carr[eé]s?|m2|m²|logements?)\b", re.IGNORECASE)
_L_CITE_RE = re.compile(r"\bL\.?\s*(\d{1,4}(?:-\d+)+)\b")

_SUBDIV_CITE_RE = re.compile(
    r"\b(?:au|du|aux|des|le|la)\s+"
    r"(?:(?P<rom>VIII|VII|VI|IV|V|III|II|I)\b|(?P<num>\d{1,2})\s*°|"
    r"(?P<ord>premier|deuxi[eè]me|troisi[eè]me|quatri[eè]me|cinqui[eè]me|sixi[eè]me|septi[eè]me|huiti[eè]me|neuvi[eè]me|dixi[eè]me)\s+alin[eé]a)"
    r"\s+de\s+l'article\s+L\.?\s*(?P<stem>\d{1,4}(?:-\d+)+)\b",
    re.IGNORECASE,
)
_ORD_TO_INT = {
    "premier": 1, "deuxieme": 2, "deuxième": 2, "troisieme": 3, "troisième": 3,
    "quatrieme": 4, "quatrième": 4, "cinquieme": 5, "cinquième": 5, "sixieme": 6, "sixième": 6,
    "septieme": 7, "septième": 7, "huitieme": 8, "huitième": 8, "neuvieme": 9, "neuvième": 9,
    "dixieme": 10, "dixième": 10,
}
_BLOC_HTML_RE = re.compile(r"<BLOC_TEXTUEL>.*?<CONTENU>(.*?)</CONTENU>", re.DOTALL)


def _count_alineas_xml(raw_xml: str) -> int:
    m = _BLOC_HTML_RE.search(raw_xml)
    if not m:
        return 0
    inner = m.group(1)
    # Séparer sur </p> et <br/> (LEGI utilise l'un ou l'autre selon l'époque de codification)
    chunks = re.split(r"</p>|<br\s*/?>", inner, flags=re.IGNORECASE)
    non_empty = [re.sub(r"<[^>]+>", "", c).strip() for c in chunks]
    return sum(1 for c in non_empty if len(c) >= 3)

# --- 2. Solveur symbolique exact SymPy (inégalités numériques + logique booléenne SAT) ---
_NUM_CONSTRAINT_RE = re.compile(
    r"^\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*(<=|>=|==|!=|<|>)\s*(-?\d+(?:\.\d+)?)\s*$"
)
_BOOL_CONSTRAINT_RE = re.compile(
    r"^\s*(?:(~|not\s+))?([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:==\s*(true|false))?\s*$",
    re.IGNORECASE,
)


def verify_formal_unsat(
    numeric_constraints: list[str],
    boolean_constraints: list[str] | None = None,
) -> dict:
    """
    Vérifie formellement dans SymPy si un ensemble de contraintes numériques (ex: ['d <= 30', 'd >= 60'])
    et/ou booléennes (ex: ['obligatoire', '~obligatoire']) est INSATISFIABLE (UNSAT = contradiction prouvée).

    Retourne :
      {
        "parsed_count": int,
        "is_unsat": bool,
        "unsat_reason": str,
        "invalid_exprs": list[str],
      }
    """
    by_var: dict[str, list] = defaultdict(list)
    bool_clauses: list = []
    invalid: list[str] = []
    parsed_count = 0

    op_map = {"<": Lt, "<=": Le, ">": Gt, ">=": Ge, "==": Eq, "!=": Ne}

    for raw in numeric_constraints or []:
        m = _NUM_CONSTRAINT_RE.match(str(raw))
        if not m:
            invalid.append(str(raw))
            continue
        var_name, op_str, num_str = m.group(1), m.group(2), m.group(3)
        sym = Symbol(var_name, real=True)
        val = float(num_str) if "." in num_str else int(num_str)
        by_var[var_name].append((sym, op_str, val, op_map[op_str](sym, val)))
        parsed_count += 1

    for raw in boolean_constraints or []:
        m = _BOOL_CONSTRAINT_RE.match(str(raw))
        if not m:
            invalid.append(str(raw))
            continue
        neg_tok, var_name, eq_val = m.group(1), m.group(2), m.group(3)
        sym = Symbol(var_name)
        is_neg = bool(neg_tok)
        if eq_val is not None and eq_val.lower() == "false":
            is_neg = not is_neg
        bool_clauses.append(Not(sym) if is_neg else sym)
        parsed_count += 1

    # 1. Vérification numérique exacte par variable (intervalles + égalités/inégalités dans SymPy)
    for var_name, items in by_var.items():
        sym = items[0][0]
        eqs = [val for _, op, val, _ in items if op == "=="]
        neqs = [val for _, op, val, _ in items if op == "!="]
        ineqs = [expr for _, op, _, expr in items if op in ("<", "<=", ">", ">=")]

        # Cas 1a : deux égalités distinctes (ex. x == 30 et x == 60)
        if len(set(eqs)) >= 2:
            vals = sorted(set(eqs))
            return {
                "parsed_count": parsed_count,
                "is_unsat": True,
                "unsat_reason": f"Égalités incompatibles sur `{var_name}` : {vals[0]} != {vals[1]}",
                "invalid_exprs": invalid,
            }

        # Cas 1b : une égalité testée contre les inégalités et !=
        if eqs:
            v = eqs[0]
            if v in neqs:
                return {
                    "parsed_count": parsed_count,
                    "is_unsat": True,
                    "unsat_reason": f"Contradiction `{var_name} == {v}` et `{var_name} != {v}`",
                    "invalid_exprs": invalid,
                }
            for _, op, bound, _ in items:
                ok = (
                    (op == "<" and v < bound)
                    or (op == "<=" and v <= bound)
                    or (op == ">" and v > bound)
                    or (op == ">=" and v >= bound)
                    or op in ("==", "!=")
                )
                if not ok:
                    return {
                        "parsed_count": parsed_count,
                        "is_unsat": True,
                        "unsat_reason": f"Contradiction `{var_name} == {v}` viole `{var_name} {op} {bound}`",
                        "invalid_exprs": invalid,
                    }

        # Cas 1c : système d'inégalités vérifié par SymPy `reduce_rational_inequalities`
        if ineqs:
            try:
                reduced = reduce_rational_inequalities([ineqs], sym)
                if reduced is False or str(reduced) == "False":
                    return {
                        "parsed_count": parsed_count,
                        "is_unsat": True,
                        "unsat_reason": f"Système d'inégalités UNSAT sur `{var_name}` : {[f'{var_name} {op} {val}' for _, op, val, _ in items]}",
                        "invalid_exprs": invalid,
                    }
            except Exception:
                pass

    # 2. Vérification booléenne exacte via solveur SAT de SymPy
    if bool_clauses:
        formula = And(*bool_clauses) if len(bool_clauses) > 1 else bool_clauses[0]
        sat = satisfiable(formula)
        if sat is False:
            return {
                "parsed_count": parsed_count,
                "is_unsat": True,
                "unsat_reason": f"Formule booléenne UNSAT (SAT SymPy) : {boolean_constraints}",
                "invalid_exprs": invalid,
            }

    return {
        "parsed_count": parsed_count,
        "is_unsat": False,
        "unsat_reason": "",
        "invalid_exprs": invalid,
    }


# --- 3. Stage 1 : Mining déterministe de clusters suspects (0 €) ---
def _parse_fr_num(tok: str) -> float | None:
    t = " ".join(tok.lower().split())
    if t in FR_NUMS:
        return float(FR_NUMS[t])
    try:
        return float(t.replace(",", ".").replace(" ", ""))
    except ValueError:
        return None


def _to_days(val: float, unit: str) -> float:
    u = unit.lower()
    if u.startswith("heure"):
        return round(val / 24.0, 2)
    if u.startswith("jour"):
        return val
    if u.startswith("semaine"):
        return val * 7.0
    if u.startswith("mois"):
        return val * 30.0
    return val * 365.0


def _extract_params(text: str) -> dict[str, set[float]]:
    out: dict[str, set[float]] = defaultdict(set)
    for m in _DELAI_RE.finditer(text):
        v = _parse_fr_num(m.group(1))
        if v is not None and v <= 365:
            out["delai_jours"].add(_to_days(v, m.group(2)))
    for m in _EUROS_RE.finditer(text):
        v = _parse_fr_num(m.group(1))
        if v is not None and v > 0:
            out["euros"].add(v)
    for m in _PCT_RE.finditer(text):
        v = _parse_fr_num(m.group(1))
        if v is not None and v <= 100:
            out["pourcentage"].add(v)
    for m in _SEUIL_RE.finditer(text):
        v = _parse_fr_num(m.group(1))
        if v is not None:
            out[f"seuil_{m.group(2).lower()[:4]}"].add(v)
    return out


def mine_candidate_pairs(slugs: list[str], *, extracted_root: Path | None = None) -> list[dict]:
    """
    Extrait les paires d'articles VIGUEUR couplés (L.<->R./D./A. et L.<->L.) présentant des
    paramètres numériques divergents sur la même unité (délais, euros, %, seuils).
    Priorise les paires L.<->R. à radical identique (risque maximal d'oubli de coordination loi/décret).
    """
    candidates: list[dict] = []
    for slug in slugs:
        cfg = CODES[slug]
        art_dir = _legitext_folder(cfg["legitext_id"], extracted_root=extracted_root) / "article"
        if not art_dir.exists():
            continue

        l_arts = {}
        r_arts = {}
        for p in art_dir.rglob("*.xml"):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if "<ETAT>VIGUEUR</ETAT>" not in txt:
                continue
            art = parse_article_xml(txt, p.stem)
            if not art.num or not art.contenu:
                continue
            cn = re.sub(r"\s+", "", art.num.upper()).replace(".", "").replace("*", "")
            if re.match(r"^L\d", cn):
                l_arts[cn[1:]] = art
            elif re.match(r"^[RDA]\d", cn):
                r_arts[cn] = art

        seen: set[tuple[str, str]] = set()
        # A) Paires L. <-> R./D./A.
        for rk, r_art in r_arts.items():
            rn = _extract_params(r_art.contenu)
            if not rn:
                continue
            exact_stem = rk[1:]
            cited_stems = set(_L_CITE_RE.findall(r_art.contenu))
            for st in ({exact_stem} | cited_stems):
                l_art = l_arts.get(st)
                if not l_art:
                    continue
                pk = (l_art.id, r_art.id)
                if pk in seen:
                    continue
                ln = _extract_params(l_art.contenu)
                shared = set(ln.keys()) & set(rn.keys())
                divs = [u for u in shared if ln[u] != rn[u] and not (ln[u] & rn[u])]
                if divs:
                    seen.add(pk)
                    is_mirror = st == exact_stem
                    candidates.append({
                        "pair_id": f"{slug}:{l_art.num}__{r_art.num}",
                        "code_slug": slug,
                        "code_titre": cfg["titre"],
                        "pair_type": "L_R_MIRROR" if is_mirror else "L_R_CITED",
                        "priority": 100 if is_mirror else 70,
                        "divergent_units": divs,
                        "art_a": {"id": l_art.id, "num": l_art.num, "text": l_art.contenu[:5000]},
                        "art_b": {"id": r_art.id, "num": r_art.num, "text": r_art.contenu[:5000]},
                    })

        # B) Paires L. <-> L. liées par citation
        for lk, l_art in l_arts.items():
            ln = _extract_params(l_art.contenu)
            if not ln:
                continue
            for st in set(_L_CITE_RE.findall(l_art.contenu)):
                if st == lk or st not in l_arts:
                    continue
                t_art = l_arts[st]
                pk = tuple(sorted((l_art.id, t_art.id)))
                if pk in seen:
                    continue
                tn = _extract_params(t_art.contenu)
                shared = set(ln.keys()) & set(tn.keys())
                divs = [u for u in shared if ln[u] != tn[u] and not (ln[u] & tn[u])]
                if divs:
                    seen.add(pk)
                    candidates.append({
                        "pair_id": f"{slug}:{l_art.num}__{t_art.num}",
                        "code_slug": slug,
                        "code_titre": cfg["titre"],
                        "pair_type": "L_L_CITED",
                        "priority": 50,
                        "divergent_units": divs,
                        "art_a": {"id": l_art.id, "num": l_art.num, "text": l_art.contenu[:5000]},
                        "art_b": {"id": t_art.id, "num": t_art.num, "text": t_art.contenu[:5000]},
                    })

    candidates.sort(key=lambda x: (-x["priority"], x["code_slug"], x["pair_id"]))
    return candidates


def mine_temporal_drift_pairs(
    slugs: list[str],
    *,
    min_l_year: int = 2021,
    min_gap_years: int = 3,
    extracted_root: Path | None = None,
) -> tuple[list[dict], list[dict]]:
    """
    Mining de désynchronisation temporelle Loi récente <-> Décret ancien (0 €) :
      1. `broken_subdivisions` : sous-pointeurs cassés déterministes (ex. décret citant "au IV"
         ou "au 7°" ou "au 5e alinéa" d'un article L. où cette subdivision n'existe plus !).
      2. `drift_candidates` : décrets R./D./A. figés (>= min_gap_years plus vieux que L.)
         citant une subdivision précise (alinéa/chiffre romain/°) d'un article L. réformé (>= min_l_year).
    """
    broken_subdivs: list[dict] = []
    drift_candidates: list[dict] = []

    for slug in slugs:
        cfg = CODES[slug]
        art_dir = _legitext_folder(cfg["legitext_id"], extracted_root=extracted_root) / "article"
        if not art_dir.exists():
            continue

        l_arts = {}
        l_alineas = {}
        r_arts = {}
        for p in art_dir.rglob("*.xml"):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if "<ETAT>VIGUEUR</ETAT>" not in txt:
                continue
            art = parse_article_xml(txt, p.stem)
            if not art.num or not art.contenu:
                continue
            cn = re.sub(r"\s+", "", art.num.upper()).replace(".", "").replace("*", "")
            if re.match(r"^L\d", cn):
                l_arts[cn[1:]] = art
                l_alineas[cn[1:]] = _count_alineas_xml(txt)
            elif re.match(r"^[RDA]\d", cn):
                r_arts[cn] = art

        seen_broken: set[tuple[str, str, str]] = set()
        seen_drift: set[tuple[str, str]] = set()

        for rk, r_art in r_arts.items():
            r_date = r_art.date_debut or ""
            for m in _SUBDIV_CITE_RE.finditer(r_art.contenu):
                st = m.group("stem")
                l_art = l_arts.get(st)
                if not l_art:
                    continue
                l_date = l_art.date_debut or ""
                rom = m.group("rom")
                num = m.group("num")
                ord_s = m.group("ord")

                broken_reason = ""
                if rom:
                    r_up = rom.upper()
                    if not re.search(rf"(?:^|[\s.;:(]){r_up}(?:\s*[.\-–°)]|\s)", l_art.contenu):
                        broken_reason = f"Subdivision '{r_up}' absente du texte actuel de {l_art.num}"
                elif num:
                    if not re.search(rf"\b{num}\s*°", l_art.contenu):
                        broken_reason = f"Subdivision '{num}°' absente du texte actuel de {l_art.num}"
                elif ord_s:
                    needed = _ORD_TO_INT.get(ord_s.lower(), 0)
                    actual = l_alineas.get(st, 999)
                    if actual > 0 and needed > actual:
                        broken_reason = f"Cite le {ord_s} alinéa ({needed}) alors que {l_art.num} n'a que {actual} alinéa(s)"

                gap_years = 0
                if len(r_date) >= 4 and len(l_date) >= 4 and r_date[:4].isdigit() and l_date[:4].isdigit():
                    gap_years = int(l_date[:4]) - int(r_date[:4])

                if broken_reason:
                    bk = (r_art.id, l_art.id, broken_reason)
                    if bk not in seen_broken:
                        seen_broken.add(bk)
                        broken_subdivs.append({
                            "pair_id": f"{slug}:{l_art.num}__{r_art.num}",
                            "code_slug": slug,
                            "code_titre": cfg["titre"],
                            "pair_type": "BROKEN_SUBDIVISION",
                            "priority": 120 + max(0, gap_years),
                            "gap_years": gap_years,
                            "trigger_cite": m.group(0),
                            "broken_reason": broken_reason,
                            "art_a": {"id": l_art.id, "num": l_art.num, "date_debut": l_date, "text": l_art.contenu[:5000]},
                            "art_b": {"id": r_art.id, "num": r_art.num, "date_debut": r_date, "text": r_art.contenu[:5000]},
                        })

                # Candidat prioritaire pour audit sémantique de dérive : soit sous-pointeur cassé,
                # soit décret plus vieux d'au moins min_gap_years citant une subdivision d'un L. réformé >= min_l_year
                is_stale_drift = (
                    gap_years >= min_gap_years
                    and len(l_date) >= 4
                    and l_date[:4].isdigit()
                    and int(l_date[:4]) >= min_l_year
                )
                if broken_reason or is_stale_drift:
                    pk = (l_art.id, r_art.id)
                    if pk not in seen_drift:
                        seen_drift.add(pk)
                        drift_candidates.append({
                            "pair_id": f"{slug}:{l_art.num}__{r_art.num}",
                            "code_slug": slug,
                            "code_titre": cfg["titre"],
                            "pair_type": "BROKEN_SUBDIV_DRIFT" if broken_reason else "TEMPORAL_SUBDIV_DRIFT",
                            "priority": (200 if broken_reason else 100) + max(0, gap_years),
                            "gap_years": gap_years,
                            "trigger_cite": m.group(0),
                            "broken_reason": broken_reason,
                            "art_a": {"id": l_art.id, "num": l_art.num, "date_debut": l_date, "text": l_art.contenu[:5000]},
                            "art_b": {"id": r_art.id, "num": r_art.num, "date_debut": r_date, "text": r_art.contenu[:5000]},
                        })

    broken_subdivs.sort(key=lambda x: (-x["priority"], x["code_slug"], x["pair_id"]))
    drift_candidates.sort(key=lambda x: (-x["priority"], x["code_slug"], x["pair_id"]))
    return broken_subdivs, drift_candidates


# --- 4. Prompts & schémas JSON stricts (Étape 2 Formalisation + Étape 3 Juge Sceptique) ---
STAGE2_SYSTEM = """Tu es un juriste-logicien expert en vérification formelle du droit français (méthode Lexifina).
On te soumet DEUX articles EN VIGUEUR d'un même code français qui contiennent des paramètres numériques différents.

TA MISSION : déterminer s'il existe une VÉRITABLE contradiction logique ou incohérence mathématique (chiffres/délais/seuils contradictoires, obligation vs interdiction incompatible, condition impossible) portant sur le MÊME objet juridique et le MÊME champ d'application, ET la formaliser en contraintes vérifiables par solveur SymPy.

RÈGLES DE RIGUEUR ABSOLUE (zéro faux positif) :
1. NE SIGNALE PAS une contradiction si les deux chiffres portent sur deux étapes, deux délais ou deux objets DIFFÉRENTS (ex. délai de dépôt vs délai d'instruction ; délai de prescription vs durée de conservation ; amende personne physique vs personne morale ; délai de droit commun vs délai dérogatoire explicite « par dérogation à… » ou « sauf… » ou « en outre-mer »).
2. Un décret R./D. qui fixe un délai/montant INFÉRIEUR ou ÉGAL à un plafond posé par la loi L. (« dans la limite de… », « au plus… ») est COMPATIBLE — pas une contradiction !
3. En revanche, si la loi L. fixe un délai/seuil/montant précis (ou un plancher/plafond) et que le décret R./D. ou l'autre article L. fixe une valeur INCOMPATIBLE pour le MÊME paramètre sans clause dérogatoire, c'est un VRAI bug (souvent un oubli de coordination après une réforme législative !).
4. Pour les contraintes formelles destinées au solveur SymPy :
   - Utilise des noms de variables ASCII simples (`delai_jours`, `amende_euros`, `seuil_salaries`, `taux_pct`).
   - Convertis tous les délais dans la MÊME unité (en jours : 1 mois = 30, 1 an = 365).
   - Format strict par contrainte numérique : `"var == 30"`, `"var <= 30"`, `"var >= 60"`, `"var < 10"`, `"var > 20"`.
   - Format strict par contrainte booléenne : `"action_autorisee"`, `"~action_autorisee"`.
   - Si aucun conflit réel : renvoie `"has_conflict": false` et des listes de contraintes vides.

Réponds STRICTEMENT en JSON valide conforme au schéma."""

STAGE2_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "has_conflict": {"type": "boolean"},
        "conflict_type": {
            "type": "string",
            "enum": [
                "NONE",
                "CONFLICTING_FIGURES",
                "CONFLICTING_RULES",
                "IMPOSSIBLE_CONDITION",
                "CONFLICTING_DEFINITIONS",
                "CIRCULAR_DEFINITION",
            ],
        },
        "same_subject_and_scope": {"type": "boolean"},
        "explicit_exception_present": {"type": "boolean"},
        "numeric_constraints": {"type": "array", "items": {"type": "string"}},
        "boolean_constraints": {"type": "array", "items": {"type": "string"}},
        "quote_a": {"type": "string"},
        "quote_b": {"type": "string"},
        "explanation": {"type": "string"},
    },
    "required": [
        "has_conflict",
        "conflict_type",
        "same_subject_and_scope",
        "explicit_exception_present",
        "numeric_constraints",
        "boolean_constraints",
        "quote_a",
        "quote_b",
        "explanation",
    ],
}

STAGE3_SKEPTIC_SYSTEM = """Tu es un Maître des requêtes au Conseil d'État chargé d'une CONTRE-EXPERTISE ADVERSARIALE.
Un compilateur formel (LLM + solveur SymPy) a signalé une prétendue contradiction logique entre deux articles EN VIGUEUR du droit français.

TA MISSION : tenter de RÉFUTER cette alerte !
Cherche activement toute lecture juridique conciliante :
- Les deux chiffres concernent-ils en réalité deux délais, étapes, personnes ou seuils distincts ?
- L'un des articles est-il une lex specialis, une dérogation implicite ou un régime sectoriel/outre-mer ?
- S'agit-il d'une imprécision de rédaction mineure sans incompatibilité réelle ?

Ne rends `"verdict": "CONFIRME"` QUE si la contradiction (ou défaut manifeste de coordination loi/décret créant deux normes incompatibles pour le même cas) résiste à toute interprétation juridique raisonnable.
Réponds STRICTEMENT en JSON valide."""

STAGE3_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "verdict": {"type": "string", "enum": ["CONFIRME", "REJETE_FAUX_POSITIF", "AMBIGUITE_REDACTIONNELLE"]},
        "severity": {"type": "string", "enum": ["HAUTE", "MOYENNE", "FAIBLE"]},
        "reasoning": {"type": "string"},
    },
    "required": ["verdict", "severity", "reasoning"],
}

DRIFT_STAGE2_SYSTEM = """Tu es un juriste-légiste senior spécialiste du contrôle de coordination entre la loi (L.) et ses décrets/arrêtés d'application (R./D./A.).
On te soumet :
- Un article LÉGISLATIF `L.` (Article A), modifié récemment (`date_debut` récente),
- Un article RÉGLEMENTAIRE `R./D./A.` (Article B), plus ancien (`date_debut` plus ancienne), qui cite explicitement une subdivision (`alinéa`, `I/II/III`, `1°/2°`) de l'article `L.`.

TA MISSION : détecter un VÉRITABLE défaut de coordination ou contradiction loi/décret causé par une réforme de `L.` sans mise à jour de `R./D./A.` :
  1. `BROKEN_SUBDIVISION_SHIFT` : `R./D./A.` renvoie au « troisième alinéa », au « II » ou au « 4° » de `L.`, mais cette subdivision N'EXISTE PLUS ou désigne désormais un TOUT AUTRE SUJET suite à une réécriture de `L.` !
  2. `CONFLICTING_QUALIFICATION` : la loi a changé la nature juridique d'un mécanisme (ex. `avis conforme` vs `avis consultatif`, `autorisation` vs `déclaration`, compétence transférée, organe supprimé/renommé) mais le décret emploie encore l'ancienne qualification incompatible.
  3. `CONFLICTING_FIGURES` : la loi a modifié un seuil, délai ou montant que le décret répète avec une ancienne valeur incompatible.
  4. `NONE` : le renvoi reste parfaitement exact et cohérent malgré l'écart de dates.

SOIS IMPITOYABLE CONTRE LES FAUX POSITIFS : si la subdivision citée existe toujours et vise bien le bon objet, renvoie `has_drift: false` et `drift_type: "NONE"`.
Réponds STRICTEMENT en JSON valide."""

DRIFT_STAGE2_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "has_drift": {"type": "boolean"},
        "drift_type": {
            "type": "string",
            "enum": ["NONE", "BROKEN_SUBDIVISION_SHIFT", "CONFLICTING_QUALIFICATION", "CONFLICTING_FIGURES"],
        },
        "quote_a": {"type": "string"},
        "quote_b": {"type": "string"},
        "explanation": {"type": "string"},
    },
    "required": ["has_drift", "drift_type", "quote_a", "quote_b", "explanation"],
}


def run_temporal_drift_audit(
    slugs: list[str],
    *,
    stage2_model: str = "claude-sonnet",
    stage3_model: str = "claude-opus",
    limit: int | None = None,
    max_budget_usd: float = 2.00,
    workers: int = 8,
    dry_run: bool = False,
    only_broken_subdiv: bool = False,
    output_path: Path = PROJECT_ROOT / "db" / "legi_drift_audit.json",
) -> dict:
    broken_subdivs, candidates = mine_temporal_drift_pairs(slugs)
    if only_broken_subdiv:
        candidates = [c for c in candidates if c.get("broken_reason")]
    if limit is not None:
        candidates = candidates[:limit]

    spec2 = resolve_model(stage2_model)
    spec3 = resolve_model(stage3_model)

    est_s2 = sum(
        spec2.compute_cost(
            tokens_in=int((len(c["art_a"]["text"]) + len(c["art_b"]["text"])) / 3.3) + 300,
            tokens_out=220,
            cache_read_tokens=400,
            is_batch=False,
        )
        for c in candidates
    )
    if dry_run:
        return {
            "dry_run": True,
            "mode": "drift",
            "slugs": slugs,
            "broken_subdivs_deterministic": len(broken_subdivs),
            "candidates_count": len(candidates),
            "stage2_model": spec2.display_name,
            "stage3_model": spec3.display_name,
            "est_stage2_usd": round(est_s2, 4),
            "sample_broken": [
                f"{b['pair_id']} ({b['art_b']['date_debut']} -> {b['art_a']['date_debut']}) : {b['broken_reason']}"
                for b in broken_subdivs[:10]
            ],
        }

    prov2 = make_provider(spec2)
    prov3 = make_provider(spec3)

    spent = 0.0
    lock = threading.Lock()
    stop_ev = threading.Event()
    stage2_flagged: list[dict] = []
    processed = 0

    def _run_s2(cand: dict) -> None:
        nonlocal spent, processed
        if stop_ev.is_set():
            return
        hint = f"\nAlerte statique détectée : {cand['broken_reason']}" if cand.get("broken_reason") else ""
        user_msg = (
            f"Code : {cand['code_titre']} | Citation analysée : « {cand['trigger_cite']} »"
            f" | Écart de date : {cand['gap_years']} ans{hint}\n\n"
            f"=== ARTICLE A (LOI) : {cand['art_a']['num']} ({cand['art_a']['id']}, en vigueur depuis {cand['art_a']['date_debut']}) ===\n"
            f"{cand['art_a']['text']}\n\n"
            f"=== ARTICLE B (DÉCRET/ARRÊTÉ) : {cand['art_b']['num']} ({cand['art_b']['id']}, en vigueur depuis {cand['art_b']['date_debut']}) ===\n"
            f"{cand['art_b']['text']}\n"
        )
        item = BatchItem(custom_id=cand["pair_id"], system_prompt=DRIFT_STAGE2_SYSTEM, user_prompt=user_msg)
        resp = prov2.call_realtime(item, json_schema=DRIFT_STAGE2_SCHEMA)
        with lock:
            spent += resp.cost_usd
            processed += 1
            if spent >= max_budget_usd * 0.72:
                stop_ev.set()
            if resp.ok and isinstance(resp.parsed, dict):
                p = resp.parsed
                if p.get("has_drift") and p.get("drift_type") != "NONE":
                    stage2_flagged.append({**cand, "stage2": p})
                    print(
                        f"  [DRIFT!] {cand['pair_id']} | {p['drift_type']} | {p['explanation'][:110]}",
                        flush=True,
                    )
            if processed % 25 == 0 or processed == len(candidates):
                print(
                    f"[Drift S2] {processed}/{len(candidates)} | flagged={len(stage2_flagged)} | spent=${spent:.4f}",
                    flush=True,
                )

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = [ex.submit(_run_s2, c) for c in candidates]
        for fut in as_completed(futs):
            fut.result()

    # Étape 3 : Contre-expertise adversariale Claude Opus 5.5
    confirmed: list[dict] = []
    ambiguous: list[dict] = []
    rejected_s3: list[dict] = []

    print(f"\n[Drift S3] Contre-expertise adversariale ({spec3.display_name}) sur {len(stage2_flagged)} alertes...", flush=True)
    for rec in stage2_flagged:
        if spent >= max_budget_usd:
            break
        s2 = rec["stage2"]
        u3 = (
            f"Code : {rec['code_titre']} ({rec['pair_type']}, écart {rec['gap_years']} ans)\n\n"
            f"=== ARTICLE A (LOI) : {rec['art_a']['num']} ({rec['art_a']['id']}, depuis {rec['art_a']['date_debut']}) ===\n{rec['art_a']['text']}\n\n"
            f"=== ARTICLE B (DÉCRET/ARRÊTÉ) : {rec['art_b']['num']} ({rec['art_b']['id']}, depuis {rec['art_b']['date_debut']}) ===\n{rec['art_b']['text']}\n\n"
            f"=== ALERTE DE DÉSYNCHRONISATION À RÉFUTER ===\n"
            f"Type : {s2['drift_type']}\n"
            f"Citation déclencheuse : {rec['trigger_cite']}\n"
            f"Extrait Loi : « {s2['quote_a']} »\n"
            f"Extrait Décret : « {s2['quote_b']} »\n"
            f"Explication Stage 2 : {s2['explanation']}\n"
        )
        item3 = BatchItem(custom_id=rec["pair_id"], system_prompt=STAGE3_SKEPTIC_SYSTEM, user_prompt=u3)
        resp3 = prov3.call_realtime(item3, json_schema=STAGE3_SCHEMA)
        spent += resp3.cost_usd
        if resp3.ok and isinstance(resp3.parsed, dict):
            rec["stage3"] = resp3.parsed
            v = resp3.parsed.get("verdict")
            if v == "CONFIRME":
                confirmed.append(rec)
                print(
                    f"  [CONFIRME · {resp3.parsed.get('severity')}] {rec['pair_id']} | {resp3.parsed.get('reasoning', '')[:120]}",
                    flush=True,
                )
            elif v == "AMBIGUITE_REDACTIONNELLE":
                ambiguous.append(rec)
            else:
                rejected_s3.append(rec)

    result = {
        "dry_run": False,
        "mode": "drift",
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "slugs": slugs,
        "stage2_model": spec2.model_id,
        "stage3_model": spec3.model_id,
        "broken_subdivs_deterministic": len(broken_subdivs),
        "candidates_scanned": processed,
        "stage2_flagged": len(stage2_flagged),
        "stage3_confirmed": len(confirmed),
        "stage3_ambiguous": len(ambiguous),
        "stage3_rejected": len(rejected_s3),
        "total_spent_usd": round(spent, 4),
        "confirmed_bugs": confirmed,
        "ambiguous_bugs": ambiguous,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def run_logic_audit(
    slugs: list[str],
    *,
    stage2_model: str = "claude-haiku",
    stage3_model: str = "claude-opus",
    limit: int | None = None,
    max_budget_usd: float = 1.50,
    workers: int = 8,
    dry_run: bool = False,
    output_path: Path = PROJECT_ROOT / "db" / "legi_logic_audit.json",
) -> dict:
    candidates = mine_candidate_pairs(slugs)
    if limit is not None:
        candidates = candidates[:limit]

    spec2 = resolve_model(stage2_model)
    spec3 = resolve_model(stage3_model)

    # Estimation prudente (~1 400 tokens in, ~260 tokens out par paire en Stage 2)
    est_s2 = sum(
        spec2.compute_cost(
            tokens_in=int((len(c["art_a"]["text"]) + len(c["art_b"]["text"])) / 3.3) + 250,
            tokens_out=280,
            cache_read_tokens=500,
            is_batch=False,
        )
        for c in candidates
    )
    if dry_run:
        return {
            "dry_run": True,
            "slugs": slugs,
            "candidates_count": len(candidates),
            "stage2_model": spec2.display_name,
            "stage3_model": spec3.display_name,
            "est_stage2_usd": round(est_s2, 4),
            "est_stage3_usd_max": round(min(25, max(5, len(candidates) // 15)) * 0.015, 4),
            "sample_pairs": [c["pair_id"] for c in candidates[:10]],
        }

    prov2 = make_provider(spec2)
    prov3 = make_provider(spec3)

    spent = 0.0
    lock = threading.Lock()
    stop_ev = threading.Event()
    stage2_unsat: list[dict] = []
    stage2_sat_rejected = 0
    stage2_no_conflict = 0
    processed = 0

    def _run_s2(cand: dict) -> None:
        nonlocal spent, stage2_sat_rejected, stage2_no_conflict, processed
        if stop_ev.is_set():
            return
        user_msg = (
            f"Code : {cand['code_titre']} ({cand['pair_type']})\n"
            f"Unités divergentes détectées : {', '.join(cand['divergent_units'])}\n\n"
            f"=== ARTICLE A : {cand['art_a']['num']} ({cand['art_a']['id']}) ===\n{cand['art_a']['text']}\n\n"
            f"=== ARTICLE B : {cand['art_b']['num']} ({cand['art_b']['id']}) ===\n{cand['art_b']['text']}\n"
        )
        item = BatchItem(custom_id=cand["pair_id"], system_prompt=STAGE2_SYSTEM, user_prompt=user_msg)
        resp = prov2.call_realtime(item, json_schema=STAGE2_SCHEMA)
        with lock:
            spent += resp.cost_usd
            processed += 1
            if spent >= max_budget_usd * 0.80:
                stop_ev.set()
            if resp.ok and isinstance(resp.parsed, dict):
                p = resp.parsed
                if (
                    p.get("has_conflict")
                    and p.get("same_subject_and_scope")
                    and not p.get("explicit_exception_present")
                    and p.get("conflict_type") != "NONE"
                ):
                    proof = verify_formal_unsat(
                        p.get("numeric_constraints", []),
                        p.get("boolean_constraints", []),
                    )
                    if proof["is_unsat"]:
                        stage2_unsat.append({
                            **cand,
                            "stage2": p,
                            "sympy_proof": proof,
                        })
                        print(
                            f"  [UNSAT!] {cand['pair_id']} | {p['conflict_type']} | {proof['unsat_reason']}",
                            flush=True,
                        )
                    else:
                        stage2_sat_rejected += 1
                else:
                    stage2_no_conflict += 1
            if processed % 50 == 0 or processed == len(candidates):
                print(
                    f"[Stage 2] {processed}/{len(candidates)} | UNSAT={len(stage2_unsat)} | "
                    f"SAT_rejetés={stage2_sat_rejected} | spent=${spent:.4f}",
                    flush=True,
                )

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = [ex.submit(_run_s2, c) for c in candidates]
        for fut in as_completed(futs):
            fut.result()

    # Étape 3 : Contre-expertise adversariale sur Claude Opus 5.5 pour les seuls cas prouvés UNSAT
    confirmed: list[dict] = []
    ambiguous: list[dict] = []
    rejected_s3: list[dict] = []

    print(f"\n[Stage 3] Contre-expertise adversariale ({spec3.display_name}) sur {len(stage2_unsat)} cas UNSAT...", flush=True)
    for rec in stage2_unsat:
        if spent >= max_budget_usd:
            break
        s2 = rec["stage2"]
        pr = rec["sympy_proof"]
        u3 = (
            f"Code : {rec['code_titre']} ({rec['pair_type']})\n\n"
            f"=== ARTICLE A : {rec['art_a']['num']} ({rec['art_a']['id']}) ===\n{rec['art_a']['text']}\n\n"
            f"=== ARTICLE B : {rec['art_b']['num']} ({rec['art_b']['id']}) ===\n{rec['art_b']['text']}\n\n"
            f"=== ALERTE FORMELLE À RÉFUTER ===\n"
            f"Type : {s2['conflict_type']}\n"
            f"Preuve SymPy : {pr['unsat_reason']}\n"
            f"Citations : A=« {s2['quote_a']} » | B=« {s2['quote_b']} »\n"
            f"Explication Stage 2 : {s2['explanation']}\n"
        )
        item3 = BatchItem(custom_id=rec["pair_id"], system_prompt=STAGE3_SKEPTIC_SYSTEM, user_prompt=u3)
        resp3 = prov3.call_realtime(item3, json_schema=STAGE3_SCHEMA)
        spent += resp3.cost_usd
        if resp3.ok and isinstance(resp3.parsed, dict):
            rec["stage3"] = resp3.parsed
            v = resp3.parsed.get("verdict")
            if v == "CONFIRME":
                confirmed.append(rec)
                print(
                    f"  [CONFIRME · {resp3.parsed.get('severity')}] {rec['pair_id']} | {resp3.parsed.get('reasoning', '')[:120]}",
                    flush=True,
                )
            elif v == "AMBIGUITE_REDACTIONNELLE":
                ambiguous.append(rec)
            else:
                rejected_s3.append(rec)

    result = {
        "dry_run": False,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "slugs": slugs,
        "stage2_model": spec2.model_id,
        "stage3_model": spec3.model_id,
        "candidates_scanned": processed,
        "stage2_no_conflict": stage2_no_conflict,
        "stage2_sat_rejected_by_sympy": stage2_sat_rejected,
        "stage2_unsat_proven": len(stage2_unsat),
        "stage3_confirmed": len(confirmed),
        "stage3_ambiguous": len(ambiguous),
        "stage3_rejected": len(rejected_s3),
        "total_spent_usd": round(spent, 4),
        "confirmed_bugs": confirmed,
        "ambiguous_bugs": ambiguous,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Auditeur formel de contradictions logiques LEGI (SymPy + Claude).")
    parser.add_argument("--mode", choices=["numeric", "drift"], default="numeric", help="'numeric' (SymPy) ou 'drift' (désynchronisation L. réformé / R. figé)")
    parser.add_argument(
        "--codes",
        nargs="+",
        default=[
            "code_commerce", "code_travail", "code_urbanisme", "code_construction",
            "code_consommation", "code_commande_publique", "code_environnement", "code_impositions_biens_services",
        ],
    )
    parser.add_argument("--stage2-model", default="claude-haiku")
    parser.add_argument("--stage3-model", default="claude-opus")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--max-budget-usd", type=float, default=1.50)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--only-broken-subdiv", action="store_true", help="(mode drift) Ne vérifier que les sous-pointeurs cassés déterministes")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.mode == "drift":
        out = args.output or (PROJECT_ROOT / "db" / "legi_drift_audit.json")
        res = run_temporal_drift_audit(
            args.codes,
            stage2_model=args.stage2_model,
            stage3_model=args.stage3_model,
            limit=args.limit,
            max_budget_usd=args.max_budget_usd,
            workers=args.workers,
            dry_run=args.dry_run,
            only_broken_subdiv=args.only_broken_subdiv,
            output_path=out,
        )
        if res.get("dry_run"):
            print(
                f"[DRY-RUN DRIFT] {res['broken_subdivs_deterministic']} sous-pointeurs cassés déterministes | "
                f"{res['candidates_count']} paires candidates | Stage 2 ({res['stage2_model']}) ~${res['est_stage2_usd']:.3f}"
            )
            for sb in res["sample_broken"]:
                print("  •", sb)
        else:
            print(
                f"\nAudit drift terminé : {res['candidates_scanned']} paires -> "
                f"{res['stage2_flagged']} alertes S2 -> {res['stage3_confirmed']} CONFIRME + "
                f"{res['stage3_ambiguous']} AMBIGUITE (rejetés S3 : {res['stage3_rejected']}) | Coût : ${res['total_spent_usd']:.4f}"
            )
        return 0

    out = args.output or (PROJECT_ROOT / "db" / "legi_logic_audit.json")
    res = run_logic_audit(
        args.codes,
        stage2_model=args.stage2_model,
        stage3_model=args.stage3_model,
        limit=args.limit,
        max_budget_usd=args.max_budget_usd,
        workers=args.workers,
        dry_run=args.dry_run,
        output_path=out,
    )
    if res.get("dry_run"):
        print(
            f"[DRY-RUN] {res['candidates_count']} paires candidates sur {len(res['slugs'])} codes | "
            f"Stage 2 ({res['stage2_model']}) ~${res['est_stage2_usd']:.3f} + "
            f"Stage 3 ({res['stage3_model']}) ~${res['est_stage3_usd_max']:.3f}"
        )
        print("  Exemples :", res["sample_pairs"][:6])
    else:
        print(
            f"\nAudit formel terminé : {res['candidates_scanned']} paires -> "
            f"{res['stage2_unsat_proven']} UNSAT (SymPy) -> "
            f"{res['stage3_confirmed']} CONFIRME + {res['stage3_ambiguous']} AMBIGUITE "
            f"(rejetés S3 : {res['stage3_rejected']}) | Coût : ${res['total_spent_usd']:.4f}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
