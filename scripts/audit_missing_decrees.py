#!/usr/bin/env python3
"""
Audit des lois potentiellement inapplicables faute de décret d'application (0 €, Open Data LEGI DILA).

Deux pistes complémentaires :
  Piste 1 — Articles officiellement GELÉS à la date sentinelle `2222-02-22` (`VIGUEUR_DIFF`),
            dont l'entrée en vigueur est juridiquement suspendue dans l'attente d'un décret,
            d'un arrêté ou d'une validation (ex. Commission européenne / aides d'État).
  Piste 2 — Articles législatifs (`L.`) en `VIGUEUR` (>= 2 ans) renvoyant impérativement
            à un décret (seuil, barème, liste, modalités de calcul, conditions obligatoires —
            hors « en tant que de besoin » et « peut fixer ») sans AUCUN article réglementaire
            `R./D./A.` qui les cite ni numérotation parallèle (`R. X-Y` / `D. X-Y`).
  (Option `--check-tar-liens` : vérifie en plus les balises `<LIEN typelien="APPLICATION">`
   dans l'archive LEGI pour écarter les décrets d'application non codifiés.)
  (Options `--visas FICHIER` / `--check-tar-visas` : écarte aussi les articles L. VISÉS par au moins un
   décret en vigueur — « Vu le code …, notamment son article L. … ». C'est là que LEGI porte la base
   légale des décrets non codifiés : les liens APPLICATION entre articles sont quasi inexistants.
   Un article visé seulement par des arrêtés reste candidat, avec l'indication `visas_arretes`.)
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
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
from scripts.audit_jurisprudence import build_code_alias_matcher, normalize_art_num, strip_accents_lower
from scripts.legi_advanced_audit import _extract_article_citations
from scripts.legi_linter import is_legislative_num, is_regulatory_num
from scripts.visas_legi import (
    DEFAULT_OUTPUT as VISAS_DEFAULT_PATH,
    extract_visa_relations,
    load_visas_index,
    save_visa_relations,
)

VIGUEUR_CACHE_PATH = PROJECT_ROOT / "db" / "legi_vigueur_cache.json"
TEMPORAL_CACHE_PATH = PROJECT_ROOT / "db" / "legi_temporal_cache.json"
DEFAULT_TAR_PATH = PROJECT_ROOT / "extracted" / "Freemium_legi_global_20261108-140000.tar.gz"
OUT_REPORT_PATH = PROJECT_ROOT / "db" / "legi_missing_decrees.json"

# ---------------------------------------------------------------------------
# Piste 1 : Articles gelés au 2222-02-22
# ---------------------------------------------------------------------------

_YEAR_IN_ACT_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_EU_WAIT_RE = re.compile(
    r"(?:commission\s+europeenne|aide\s+d'etat|traite\s+sur\s+le\s+fonctionnement|"
    r"decision\s+de\s+la\s+commission|reglement\s+\(ue\)|conformite\s+avec\s+le\s+droit\s+de\s+l'union)",
    re.IGNORECASE,
)


def analyze_frozen_2222(vigueur_articles: list[dict], temporal_cache: dict) -> dict:
    vigueur_keys = {(a["code_slug"], a["norm_num"]) for a in vigueur_articles}
    vdiff = temporal_cache.get("vigueur_diff", [])

    items: list[dict] = []
    for a in vdiff:
        if a.get("date_debut") != "2222-02-22":
            continue
        slug = a["code_slug"]
        norm_num = a["norm_num"]
        txt = a.get("text") or ""
        norm_txt = strip_accents_lower(txt)
        src_act = a.get("source_act") or ""

        is_leg = is_legislative_num(norm_num) or (
            not is_regulatory_num(norm_num)
            and slug in ("code_civil", "code_penal", "code_impots", "code_douanes", "code_proc_pen")
        )
        # Extraire l'année d'origine du texte bloqué
        yr = None
        m_yr = _YEAR_IN_ACT_RE.search(src_act)
        if m_yr:
            yr = int(m_yr.group(1))

        # Classifier la cause probable du gel
        if _EU_WAIT_RE.search(norm_txt):
            reason = "ATTENTE_COMMISSION_EU"
        elif "decret" in norm_txt:
            reason = "ATTENTE_DECRET_OU_CONDITION"
        elif "arrete" in norm_txt:
            reason = "ATTENTE_ARRETE_OU_CONDITION"
        else:
            reason = "CONDITION_SUSPENSIVE_LOI"

        already_exists_in_vigueur = (slug, norm_num) in vigueur_keys
        items.append({
            "code_slug": slug,
            "code_label": CODES.get(slug, {}).get("titre", slug),
            "art_id": a["art_id"],
            "art_num": a["num"],
            "norm_num": norm_num,
            "is_legislative": is_leg,
            "already_in_vigueur": already_exists_in_vigueur,
            "origin_year": yr,
            "years_frozen": (2026 - yr) if yr else None,
            "source_act": src_act,
            "reason": reason,
            "snippet": txt[:240],
        })

    items.sort(key=lambda x: (x["origin_year"] or 9999, x["code_slug"], x["art_num"]))

    # Regrouper par loi/acte d'origine (beaucoup d'articles proviennent d'une même loi)
    by_act: dict[str, dict] = {}
    for x in items:
        act_base = x["source_act"].split(" - art.")[0].strip() if x["source_act"] else "(acte non renseigné)"
        if act_base not in by_act:
            by_act[act_base] = {
                "act": act_base,
                "origin_year": x["origin_year"],
                "years_frozen": x["years_frozen"],
                "articles_count": 0,
                "legislative_count": 0,
                "codes": set(),
                "sample_arts": [],
            }
        g = by_act[act_base]
        g["articles_count"] += 1
        if x["is_legislative"]:
            g["legislative_count"] += 1
        g["codes"].add(x["code_slug"])
        if len(g["sample_arts"]) < 5:
            g["sample_arts"].append(f"{x['code_slug']}:{x['art_num']}")

    grouped_acts = sorted(
        [
            {**v, "codes": sorted(v["codes"])}
            for v in by_act.values()
        ],
        key=lambda x: (x["origin_year"] or 9999, -x["articles_count"]),
    )

    return {
        "total_frozen_2222": len(items),
        "legislative_frozen": sum(1 for x in items if x["is_legislative"]),
        "brand_new_never_in_force": sum(1 for x in items if not x["already_in_vigueur"]),
        "frozen_gt_2y": sum(1 for x in items if (x["years_frozen"] or 0) >= 2),
        "frozen_gt_5y": sum(1 for x in items if (x["years_frozen"] or 0) >= 5),
        "by_reason": dict(Counter(x["reason"] for x in items)),
        "by_code": Counter(x["code_slug"] for x in items).most_common(15),
        "grouped_by_act": grouped_acts,
        "items": items,
    }


# ---------------------------------------------------------------------------
# Piste 2 : Articles L. codifiés réclamant un décret indispensable sans R./D.
# ---------------------------------------------------------------------------

# Renvois impératifs vers un paramètre matériellement indispensable (seuil, barème, liste, calcul, etc.)
_MANDATORY_DECREE_RE = re.compile(
    r"(?:"
    r"(?:les?\s+(?:seuil|plafond|bareme|taux|tarif|montant|liste|perimetre|delai|duree|nombre|pourcentage|composition|modalites\s+de\s+calcul|criteres|conditions\s+d'application|modalites\s+d'application|regles\s+de\s+calcul)s?[^.;]{0,75}?"
    r"(?:est|sont)\s+(?:fixe|determine|defini|etabli|arrete)[es]?\s+par\s+(?:un\s+)?decret(?:\s+en\s+conseil\s+d'etat)?)"
    r"|"
    r"(?:un\s+decret(?:\s+en\s+conseil\s+d'etat)?\s+(?:fixe|determine|definit|etablit)\s+"
    r"(?:les?\s+(?:seuil|plafond|bareme|taux|tarif|montant|liste|perimetre|delai|duree|composition|modalites\s+de\s+calcul|criteres|conditions\s+d'application|modalites\s+d'application)s?))"
    r")",
    re.IGNORECASE,
)

# Exclusions : décrets facultatifs / de confort (« en tant que de besoin », « peut ») ou décret individuel (nomination, dissolution, déclaration d'utilité publique, décret en conseil des ministres)
_OPTIONAL_OR_INDIV_DECREE_RE = re.compile(
    r"(?:en\s+tant\s+que\s+de\s+besoin|le\s+cas\s+echeant|peut\s+(?:fixer|preciser|prevoir|determiner|definir|etendre|modifier|adapter)|"
    r"peuvent\s+(?:fixer|preciser|prevoir|determiner)|"
    r"decret\s+en\s+conseil\s+des\s+ministres|decret\s+du\s+president|"
    r"declare[es]?\s+d'utilite\s+publique|nomme[es]?\s+par\s+decret|"
    r"dissous\s+par\s+decret|autorise[es]?\s+par\s+decret|approuve[es]?\s+par\s+decret|"
    r"cree[es]?\s+par\s+decret|classe[es]?\s+par\s+decret|delimite[es]?\s+par\s+decret|"
    r"reconnu[es]?\s+d'utilite\s+publique|decret\s+de\s+naturalisation|"
    r"decret\s+simple\s+pris\s+sur\s+le\s+rapport|pour\s+chaque\s+|"
    r"dans\s+sa\s+redaction|anterieurement\s+au|jusqu'au\s+\d)",
    re.IGNORECASE,
)

# Indice fort que le décret est matériellement BLOQUANT (valeur numérique/liste/calcul absente de la loi)
_HARD_BLOCKER_RE = re.compile(
    r"\b(?:seuil|plafond|bareme|taux|tarif|montant|liste|perimetre|pourcentage|composition|modalites\s+de\s+calcul|criteres|duree|delai)s?\b",
    re.IGNORECASE,
)


def _parallel_reg_keys(norm_l: str) -> list[str]:
    """Pour `L123-4`, renvoie les numéros réglementaires parallèles (`R123-4`, `D123-4`, `A123-4`, `R*123-4`...)."""
    m = re.match(r"^(?:LO|L)(.*)$", norm_l)
    if not m:
        return []
    body = m.group(1)
    return [f"R{body}", f"D{body}", f"A{body}", f"R*{body}", f"D*{body}", f"R{body}-1", f"D{body}-1"]


def scan_codified_l_without_reg(
    vigueur_articles: list[dict],
    *,
    max_date_debut: str = "2024-12-31",
    visas_index: dict[tuple[str, str], dict] | None = None,
) -> dict:
    """
    Repère les articles `L.` en `VIGUEUR` (dans les codes à préfixes L/R/D) qui exigent
    un décret matériellement bloquant sans aucun `R./D./A.` qui les cite ni numérotation parallèle.
    Si `visas_index` est fourni (voir `scripts/visas_legi.py`), un article visé par au moins un
    décret en vigueur est aussi considéré comme appliqué.
    """
    all_slugs = {a["code_slug"] for a in vigueur_articles}
    (forward_pat, reverse_pat, code_tail_pat), alias_to_slug = build_code_alias_matcher(all_slugs)

    # Identifier les codes qui ont une VRAIE partie réglementaire codifiée (>= 20 articles R/D)
    reg_count_by_code: Counter[str] = Counter()
    reg_nums_by_code: dict[str, set[str]] = defaultdict(set)
    reg_prefixes_by_code: dict[str, set[str]] = defaultdict(set)  # ex: "123-4" -> match R123-4-1, D123-4-2
    prefixed_codes: set[str] = set()
    nums_by_code: dict[str, set[str]] = defaultdict(set)

    for a in vigueur_articles:
        sl = a["code_slug"]
        nn = a["norm_num"]
        nums_by_code[sl].add(nn)
        if is_regulatory_num(nn):
            reg_count_by_code[sl] += 1
            reg_nums_by_code[sl].add(nn)
            # Stocker la racine numérique sans préfixe R/D/A/* (ex: "R123-4-1" -> "123-4-1" et "123-4")
            body = re.sub(r"^[RDA]\*?", "", nn)
            reg_prefixes_by_code[sl].add(body)
            parts = body.split("-")
            if len(parts) >= 2:
                reg_prefixes_by_code[sl].add("-".join(parts[:2]))

    for sl, nums in nums_by_code.items():
        if nums and sum(1 for x in nums if re.match(r"^(?:LO|L|R|D|A)\d", x)) / len(nums) > 0.70:
            prefixed_codes.add(sl)

    codes_with_reg_part = {sl for sl, cnt in reg_count_by_code.items() if cnt >= 20}

    # Construire l'index inverse : quels articles L. sont cités par au moins un article R./D./A. ?
    cited_by_reg: dict[tuple[str, str], list[str]] = defaultdict(list)
    for a in vigueur_articles:
        if not is_regulatory_num(a["norm_num"]):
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
            cited_by_reg[(c["tgt_code"], c["tgt_norm"])].append(f"{a['code_slug']}:{a['num']}")

    candidates: list[dict] = []
    total_l_asking_decree = 0
    total_l_covered_by_reg = 0
    total_l_covered_by_visas = 0

    for a in vigueur_articles:
        sl = a["code_slug"]
        nn = a["norm_num"]
        if sl not in codes_with_reg_part or not is_legislative_num(nn):
            continue
        if "annexe" in sl or a["num"].lower().startswith("annexe"):
            continue
        dd = a.get("date_debut") or ""
        if not dd or dd > max_date_debut:
            continue

        txt = a.get("text") or ""
        if "decret" not in strip_accents_lower(txt):
            continue
        norm = strip_accents_lower(txt)

        m = _MANDATORY_DECREE_RE.search(norm)
        if not m:
            continue
        s0, e0 = m.span()
        local = norm[max(0, s0 - 90) : min(len(norm), e0 + 90)]
        if _OPTIONAL_OR_INDIV_DECREE_RE.search(local):
            continue

        total_l_asking_decree += 1

        # Vérification 1 : cité explicitement par un R./D./A. ?
        if (sl, nn) in cited_by_reg:
            total_l_covered_by_reg += 1
            continue

        # Vérification 2 : numérotation parallèle exacte ou sous-article (L123-4 -> R123-4 ou R123-4-1)
        body = re.sub(r"^(?:LO|L)", "", nn)
        if any(pk in reg_nums_by_code[sl] for pk in _parallel_reg_keys(nn)) or body in reg_prefixes_by_code[sl]:
            total_l_covered_by_reg += 1
            continue

        # Vérification 3 (option) : visé par au moins un décret en vigueur (« Vu le code …, notamment son article … »)
        visa = visas_index.get((sl, nn)) if visas_index is not None else None
        if visa is not None and visa["decrets"] > 0:
            total_l_covered_by_visas += 1
            continue

        is_hard_blocker = bool(_HARD_BLOCKER_RE.search(m.group(0)))
        candidates.append({
            "code_slug": sl,
            "code_label": CODES.get(sl, {}).get("titre", sl),
            "art_id": a["art_id"],
            "art_num": a["num"],
            "norm_num": nn,
            "date_debut": dd,
            "section_path": a.get("section_path", ""),
            "hard_blocker": is_hard_blocker,
            "match": txt[s0:e0].strip(),
            "snippet": txt[max(0, s0 - 80) : min(len(txt), e0 + 110)].strip(),
            "has_application_lien": None,  # vérifié par --check-tar-liens
            "application_liens": [],
            # vérifiés par --visas / --check-tar-visas (None = non vérifié)
            "visas_decrets": None if visas_index is None else 0,
            "visas_arretes": None if visas_index is None else (visa["arretes"] if visa else 0),
            "visas_exemples": [] if visa is None else visa["exemples"],
        })

    # Prioriser les "hard blockers" (seuil/barème/liste/taux/montant/calcul) et les lois récentes (2015-2024)
    candidates.sort(key=lambda x: (not x["hard_blocker"], -(int(x["date_debut"][:4]) if x["date_debut"][:4].isdigit() else 0), x["code_slug"]))

    stats = {
        "codes_with_reg_part": len(codes_with_reg_part),
        "l_articles_asking_mandatory_decree_gt_2y": total_l_asking_decree,
        "covered_by_codified_reg_or_parallel_num": total_l_covered_by_reg,
        "uncovered_in_code_candidates": len(candidates),
        "uncovered_hard_blockers": sum(1 for x in candidates if x["hard_blocker"]),
    }
    if visas_index is not None:
        stats["covered_by_decree_visas"] = total_l_covered_by_visas
        stats["candidates_vises_par_arretes_seulement"] = sum(1 for x in candidates if x["visas_arretes"])

    return {
        "stats": stats,
        "by_code": Counter(x["code_slug"] for x in candidates if x["hard_blocker"]).most_common(15),
        "candidates": candidates,
    }


def enrich_with_tar_application_liens(candidates: list[dict], tar_path: Path) -> int:
    """Vérifie dans l'archive LEGI XML les balises `<LIEN typelien="APPLICATION">` des articles L. candidats."""
    target_ids = {c["art_id"] for c in candidates}
    found_liens: dict[str, list[str]] = {}
    t0 = time.time()

    with tarfile.open(tar_path, "r|gz") as tar:
        for member in tar:
            if not member.isfile() or not member.name.endswith(".xml"):
                continue
            # Vérification ultra-rapide sur le nom de fichier `LEGIARTI...xml` !
            base = member.name.rsplit("/", 1)[-1]
            art_id = base[:-4]
            if art_id not in target_ids:
                continue
            f = tar.extractfile(member)
            if f is None:
                continue
            try:
                root = ET.fromstring(f.read())
            except ET.ParseError:
                continue
            app_liens: list[str] = []
            for lien in root.findall(".//LIENS/LIEN"):
                tl = (lien.attrib.get("typelien") or "").upper()
                nat = (lien.attrib.get("naturetexte") or "").upper()
                lbl = " ".join((lien.text or "").split())
                if tl in ("APPLICATION", "APPLIQUE") or (tl == "CITATION" and nat in ("DECRET", "ARRETE")):
                    if lbl:
                        app_liens.append(f"[{tl}] {lbl[:120]}")
            found_liens[art_id] = app_liens
            if len(found_liens) == len(target_ids):
                break

    still_orphan = 0
    for c in candidates:
        liens = found_liens.get(c["art_id"], [])
        c["application_liens"] = liens[:5]
        c["has_application_lien"] = len(liens) > 0
        if not liens:
            still_orphan += 1

    print(
        f"[MISSING-DEC] Vérification <LIENS> XML terminée en {time.time() - t0:.1f}s : "
        f"{len(found_liens)}/{len(target_ids)} vérifiés | {still_orphan} sans aucun lien APPLICATION/DECRET.",
        flush=True,
    )
    return still_orphan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit des lois potentiellement sans décret d'application (0 €).")
    parser.add_argument("--check-tar-liens", action="store_true", help="Vérifie aussi les balises <LIEN APPLICATION> dans le tar.gz.")
    parser.add_argument("--tar", type=Path, default=DEFAULT_TAR_PATH)
    parser.add_argument("--output", type=Path, default=OUT_REPORT_PATH)
    parser.add_argument(
        "--visas",
        type=Path,
        default=None,
        help="Relations de visas pré-calculées (JSON de scripts/visas_legi.py) : écarte les articles visés par un décret",
    )
    parser.add_argument(
        "--check-tar-visas",
        action="store_true",
        help=f"Extraire les visas depuis --tar (passe légère sur /texte/version/) et les enregistrer dans {VISAS_DEFAULT_PATH.name}",
    )
    args = parser.parse_args(argv)

    t0 = time.time()
    vigueur = json.loads(VIGUEUR_CACHE_PATH.read_text(encoding="utf-8"))
    tcache = json.loads(TEMPORAL_CACHE_PATH.read_text(encoding="utf-8"))

    print("[1/2] Analyse des articles officiellement gelés au 2222-02-22...", flush=True)
    p1 = analyze_frozen_2222(vigueur, tcache)
    print(
        f"  -> {p1['total_frozen_2222']} articles gelés | {p1['legislative_frozen']} législatifs | "
        f"{p1['brand_new_never_in_force']} jamais entrés en vigueur | "
        f"gelés >= 2 ans : {p1['frozen_gt_2y']} | >= 5 ans : {p1['frozen_gt_5y']}",
        flush=True,
    )

    visas_index = None
    if args.check_tar_visas:
        if not args.tar.exists():
            print(f"[MISSING-DEC] Archive introuvable pour --check-tar-visas : {args.tar}", file=sys.stderr)
            return 2
        print("[visas] Extraction des visas des décrets et arrêtés en vigueur...", flush=True)
        relations, vstats = extract_visa_relations(args.tar)
        save_visa_relations(relations, vstats, VISAS_DEFAULT_PATH, archive=args.tar.name)
        print(f"  -> {vstats} -> {VISAS_DEFAULT_PATH}", flush=True)
        visas_index = load_visas_index(VISAS_DEFAULT_PATH)
    elif args.visas is not None:
        visas_index = load_visas_index(args.visas)

    print("[2/2] Scan inverse L. -> R./D. sur les 69 codes...", flush=True)
    p2 = scan_codified_l_without_reg(vigueur, max_date_debut="2024-12-31", visas_index=visas_index)
    print(f"  -> {p2['stats']}", flush=True)

    if args.check_tar_liens and args.tar.exists():
        hard_cands = [c for c in p2["candidates"] if c["hard_blocker"]]
        still_orphan = enrich_with_tar_application_liens(hard_cands, args.tar)
        p2["stats"]["hard_blockers_without_any_xml_lien"] = still_orphan

    report = {
        "piste1_frozen_2222": p1,
        "piste2_missing_reg_in_codes": p2,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[MISSING-DEC] Terminé en {time.time() - t0:.1f}s -> {args.output}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
