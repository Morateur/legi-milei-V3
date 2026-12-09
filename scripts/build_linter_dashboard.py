#!/usr/bin/env python3
"""
Génère l'explorateur HTML interactif autonome `docs/linter.html` (« Compilateur LEGI — 5 familles façon Lexifina »)
ainsi que les exports ouverts `data/linter_summary.json` et `data/linter_faults.csv` à partir de :
  - `db/legi_linter_report.json` (Étage 1 — 0 €, 69 codes : reference, outdated, numbering, wording)
  - `db/legi_drift_audit.json`   (Étage 2 — famille logic : désynchronisations loi/décret certifiées Opus 5.5)
  - `db/legi_logic_audit.json`   (Étage 2 — famille logic : avis conforme vs avis consultatif)
"""
from __future__ import annotations
from collections import Counter
import csv
from datetime import datetime
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.codes import CODES

LINTER_REPORT = PROJECT_ROOT / "db" / "legi_linter_report.json"
DRIFT_REPORT = PROJECT_ROOT / "db" / "legi_drift_audit.json"
LOGIC_REPORT = PROJECT_ROOT / "db" / "legi_logic_audit.json"
ADVANCED_REPORT = PROJECT_ROOT / "db" / "legi_advanced_audit.json"
BAROMETRE_REPORT = PROJECT_ROOT / "db" / "barometre_missing_decrees.json"
MISSING_DEC_REPORT = PROJECT_ROOT / "db" / "legi_missing_decrees.json"
TNC_REPORT = PROJECT_ROOT / "db" / "legi_tnc_audit.json"
KALI_REPORT = PROJECT_ROOT / "db" / "kali_audit.json"
OUT_HTML = PROJECT_ROOT / "docs" / "linter.html"
OUT_SUMMARY = PROJECT_ROOT / "data" / "linter_summary.json"
OUT_CSV = PROJECT_ROOT / "data" / "linter_faults.csv"
OUT_ADV_SUMMARY = PROJECT_ROOT / "data" / "advanced_audit_summary.json"

FAMILY_LABELS = {
    "logic": "Logique & coordination (Opus 5.5)",
    "reference": "Renvois cassés, décrets zombies & cycles",
    "outdated": "Droit dépassé (institutions, francs & dead code expiré)",
    "numbering": "Numérotation interne (doublons / sauts)",
    "wording": "Coquilles mécaniques (mots doublés / « »)",
    "upcoming": "Audit préventif (VIGUEUR_DIFF / ABROGE_DIFF)",
    "missing_decree": "Décrets manquants & lois gelées (Baromètre AN × LEGI)",
    "tnc": "Textes non codifiés en vigueur (Lois, ordonnances & décrets hors codes)",
    "kali": "Conventions collectives nationales (KALI / IDCC étendues)",
}


def _code_label(slug: str) -> str:
    return CODES.get(slug, {}).get("titre", slug)


def build_linter_dashboard(
    *,
    linter_path: Path = LINTER_REPORT,
    drift_path: Path = DRIFT_REPORT,
    logic_path: Path = LOGIC_REPORT,
    advanced_path: Path = ADVANCED_REPORT,
    barometre_path: Path = BAROMETRE_REPORT,
    missing_dec_path: Path = MISSING_DEC_REPORT,
    tnc_path: Path = TNC_REPORT,
    kali_path: Path = KALI_REPORT,
    out_html: Path = OUT_HTML,
    out_summary: Path = OUT_SUMMARY,
    out_csv: Path = OUT_CSV,
    out_adv_summary: Path = OUT_ADV_SUMMARY,
) -> dict:
    records: list[dict] = []
    adv_data: dict = json.loads(advanced_path.read_text(encoding="utf-8")) if advanced_path.exists() else {}
    baro_data: dict = json.loads(barometre_path.read_text(encoding="utf-8")) if barometre_path.exists() else {}
    frozen_data: dict = (json.loads(missing_dec_path.read_text(encoding="utf-8")).get("piste1_frozen_2222") or {}) if missing_dec_path.exists() else {}
    tnc_data: dict = json.loads(tnc_path.read_text(encoding="utf-8")) if tnc_path.exists() else {}
    kali_data: dict = json.loads(kali_path.read_text(encoding="utf-8")) if kali_path.exists() else {}
    blame_lookup: dict = (adv_data.get("module3_git_blame") or {}).get("blame_lookup", {})

    # 1. Famille `logic` (Étage 2 — certifié par contre-expertise Claude Opus 5.5)
    if drift_path.exists():
        dr = json.loads(drift_path.read_text(encoding="utf-8"))
        for b in dr.get("confirmed_bugs", []):
            reason = (b.get("stage3", {}).get("reasoning") or "").strip()
            if reason.lower().startswith("le grief") and "infondé" in reason.lower()[:120]:
                continue
            records.append({
                "fam": "logic",
                "kind": "DRIFT_CERTIFIE",
                "proof": "certifié Opus 5.5",
                "sev": b.get("stage3", {}).get("severity", "MOYENNE"),
                "code": _code_label(b["code_slug"]),
                "slug": b["code_slug"],
                "src_num": b["art_b"]["num"],
                "src_id": b["art_b"]["id"],
                "tgt_code": _code_label(b["code_slug"]),
                "tgt_num": b["art_a"]["num"],
                "tgt_id": b["art_a"]["id"],
                "title": f"{b['art_b']['num']} ({b['art_b'].get('date_debut','')[:4]}) → {b['art_a']['num']} ({b['art_a'].get('date_debut','')[:4]}) : {b.get('trigger_cite','')}",
                "detail": reason,
                "badge": f"Loi / Décret · {b.get('stage2', {}).get('drift_type', 'DÉSYNCHRO')}",
            })

    if logic_path.exists():
        lg = json.loads(logic_path.read_text(encoding="utf-8"))
        for b in lg.get("confirmed_bugs", []) + lg.get("ambiguous_bugs", []):
            if b.get("pair_id") == "code_construction:L411-5-1__D411-2":
                records.append({
                    "fam": "logic",
                    "kind": "QUALIFICATION_CONFLIT",
                    "proof": "certifié Opus 5.5",
                    "sev": "MOYENNE",
                    "code": _code_label(b["code_slug"]),
                    "slug": b["code_slug"],
                    "src_num": b["art_b"]["num"],
                    "src_id": b["art_b"]["id"],
                    "tgt_code": _code_label(b["code_slug"]),
                    "tgt_num": b["art_a"]["num"],
                    "tgt_id": b["art_a"]["id"],
                    "title": f"{b['art_b']['num']} (avis consultatif) vs {b['art_a']['num']} (avis conforme — loi 3DS)",
                    "detail": (b.get("stage3", {}).get("reasoning") or "").strip(),
                    "badge": "Loi / Décret · CONFLIT DE QUALIFICATION",
                })

    codes_scanned = 0
    vigueur_scanned = 0
    top_defunct: list[list] = []

    if linter_path.exists():
        lr = json.loads(linter_path.read_text(encoding="utf-8"))
        s = lr.get("summary", {})
        codes_scanned = int(s.get("codes_scanned", 0))
        vigueur_scanned = int(s.get("vigueur_articles_scanned", 0))
        top_defunct = lr.get("top_defunct_institutions", [])[:12]

        # 2. Famille `outdated` : Francs + Institutions disparues
        for x in lr.get("anachronism_francs", []):
            records.append({
                "fam": "outdated",
                "kind": "FRANCS",
                "proof": "prouvé statique",
                "sev": "MOYENNE",
                "code": _code_label(x["code_slug"]),
                "slug": x["code_slug"],
                "src_num": x["art_num"],
                "src_id": x["art_id"],
                "tgt_code": "",
                "tgt_num": x["match"],
                "tgt_id": "",
                "title": f"Art. {x['art_num']} — Montant encore exprimé en francs : « {x['match']} »",
                "detail": x["snippet"],
                "badge": "Texte dépassé · FRANCS",
            })

        for x in lr.get("defunct_institutions", []):
            records.append({
                "fam": "outdated",
                "kind": f"INST_{x['institution_key']}",
                "proof": "prouvé statique",
                "sev": "MOYENNE",
                "code": _code_label(x["code_slug"]),
                "slug": x["code_slug"],
                "src_num": x["art_num"],
                "src_id": x["art_id"],
                "tgt_code": "",
                "tgt_num": x["institution_key"],
                "tgt_id": "",
                "title": f"Art. {x['art_num']} — Cite une institution supprimée : {x['institution_label']}",
                "detail": x["snippet"],
                "badge": f"Texte dépassé · {x['institution_key']}",
            })

        # 3. Famille `numbering` : Doublons & sauts de subdivisions (hors annexes multi-chapitres)
        for x in lr.get("numbering_faults", []):
            if "annexe" in (x.get("art_num") or "").lower():
                continue
            records.append({
                "fam": "numbering",
                "kind": x["kind"],
                "proof": "mécanique",
                "sev": "MOYENNE" if x["kind"] == "DUPLICATE_SUBDIVISION" else "FAIBLE",
                "code": _code_label(x["code_slug"]),
                "slug": x["code_slug"],
                "src_num": x["art_num"],
                "src_id": x["art_id"],
                "tgt_code": "",
                "tgt_num": "",
                "tgt_id": "",
                "title": f"Art. {x['art_num']} — {x['detail']}",
                "detail": x["snippet"],
                "badge": f"Numérotation · {x['kind']}",
            })

        # 4. Famille `wording` : Mots doublés & guillemets déséquilibrés
        for x in lr.get("wording_dup_words", []):
            records.append({
                "fam": "wording",
                "kind": "DUPLICATE_WORD",
                "proof": "mécanique",
                "sev": "FAIBLE",
                "code": _code_label(x["code_slug"]),
                "slug": x["code_slug"],
                "src_num": x["art_num"],
                "src_id": x["art_id"],
                "tgt_code": "",
                "tgt_num": x["match"],
                "tgt_id": "",
                "title": f"Art. {x['art_num']} — Mot doublé involontaire : « {x['match']} »",
                "detail": x["snippet"],
                "badge": "Coquille · MOT DOUBLÉ",
            })

        for x in lr.get("wording_unbalanced_guillemets", []):
            records.append({
                "fam": "wording",
                "kind": "UNBALANCED_GUILLEMETS",
                "proof": "mécanique",
                "sev": "FAIBLE",
                "code": _code_label(x["code_slug"]),
                "slug": x["code_slug"],
                "src_num": x["art_num"],
                "src_id": x["art_id"],
                "tgt_code": "",
                "tgt_num": "",
                "tgt_id": "",
                "title": f"Art. {x['art_num']} — {x['detail']}",
                "detail": x["snippet"],
                "badge": "Coquille · GUILLEMETS",
            })

        # 5. Famille `reference` : Décrets zombies + subdivisions abrogées/inexistantes + pointeurs morts
        for x in lr.get("dangling_subdiv_abroge", []):
            records.append({
                "fam": "reference",
                "kind": "SUBDIV_ABROGEE",
                "proof": "prouvé statique",
                "sev": "HAUTE",
                "code": _code_label(x["src_code"]),
                "slug": x["src_code"],
                "src_num": x["src_art_num"],
                "src_id": x["src_art_id"],
                "tgt_code": _code_label(x["tgt_code"]),
                "tgt_num": f"{x['tgt_art_num']} ({x['subdiv']})",
                "tgt_id": x.get("tgt_art_id", ""),
                "title": f"Art. {x['src_art_num']} → subdivision {x['subdiv']} de l'art. {x['tgt_art_num']} (marquée ABROGÉE)",
                "detail": f"{x['snippet']}  |  Cible : {x.get('tgt_snippet', '')}",
                "badge": f"Renvoi cassé · SUBDIVISION ABROGÉE ({x['subdiv']})",
            })

        for x in lr.get("dangling_subdiv_missing", []):
            records.append({
                "fam": "reference",
                "kind": "SUBDIV_INEXISTANTE",
                "proof": "prouvé statique",
                "sev": "MOYENNE",
                "code": _code_label(x["src_code"]),
                "slug": x["src_code"],
                "src_num": x["src_art_num"],
                "src_id": x["src_art_id"],
                "tgt_code": _code_label(x["tgt_code"]),
                "tgt_num": f"{x['tgt_art_num']} ({x['subdiv']})",
                "tgt_id": x.get("tgt_art_id", ""),
                "title": f"Art. {x['src_art_num']} → subdivision {x['subdiv']} absente de l'art. {x['tgt_art_num']} ({_code_label(x['tgt_code'])})",
                "detail": f"{x['snippet']}  |  Cible : {x.get('tgt_snippet', '')}",
                "badge": f"Renvoi cassé · SUBDIVISION INEXISTANTE ({x['subdiv']})",
            })

        orphan_keys: set[tuple[str, str, str]] = set()
        for x in lr.get("orphan_decrees", []):
            orphan_keys.add((x["src_art_id"], x["tgt_code"], x["tgt_norm"]))
            bl = blame_lookup.get(f"{x['src_art_id']}|{x['tgt_code']}|{x['tgt_norm']}", {})
            bl_act = bl.get("act", "")
            bl_age = bl.get("age")
            bl_suffix = f" · Blame : {bl_act}" if bl_act else ""
            age_suffix = f" ({bl_age:.1f} ans)" if isinstance(bl_age, (int, float)) else ""
            records.append({
                "fam": "reference",
                "kind": "ORPHAN_DECREE",
                "proof": "prouvé statique",
                "sev": "HAUTE",
                "code": _code_label(x["src_code"]),
                "slug": x["src_code"],
                "src_num": x["src_art_num"],
                "src_id": x["src_art_id"],
                "tgt_code": _code_label(x["tgt_code"]),
                "tgt_num": x["tgt_art_num"],
                "tgt_id": bl.get("tgt_id", ""),
                "blame_act": bl_act,
                "age_years": bl_age if bl_age is not None else "",
                "title": f"Art. {x['src_art_num']} → {x['tgt_art_num'].upper()} ({x['tgt_etat']} le {x.get('tgt_date_fin', '?')}{age_suffix})",
                "detail": x["snippet"] + bl_suffix,
                "badge": f"Renvoi cassé · DÉCRET ZOMBIE ({x['tgt_etat']})",
            })

        for x in lr.get("dangling_ref_abroge", []):
            if (x["src_art_id"], x["tgt_code"], x["tgt_norm"]) in orphan_keys:
                continue
            bl = blame_lookup.get(f"{x['src_art_id']}|{x['tgt_code']}|{x['tgt_norm']}", {})
            bl_act = bl.get("act", "")
            bl_age = bl.get("age")
            bl_suffix = f" · Blame : {bl_act}" if bl_act else ""
            age_suffix = f" ({bl_age:.1f} ans)" if isinstance(bl_age, (int, float)) else ""
            records.append({
                "fam": "reference",
                "kind": "DANGLING_ABROGE",
                "proof": "prouvé statique",
                "sev": "MOYENNE" if x.get("explicit") else "FAIBLE",
                "code": _code_label(x["src_code"]),
                "slug": x["src_code"],
                "src_num": x["src_art_num"],
                "src_id": x["src_art_id"],
                "tgt_code": _code_label(x["tgt_code"]),
                "tgt_num": x["tgt_art_num"],
                "tgt_id": bl.get("tgt_id", ""),
                "blame_act": bl_act,
                "age_years": bl_age if bl_age is not None else "",
                "title": f"Art. {x['src_art_num']} → {x['tgt_art_num'].upper()} du {_code_label(x['tgt_code'])} ({x['tgt_etat']} le {x.get('tgt_date_fin', '?')}{age_suffix})",
                "detail": x["snippet"] + bl_suffix,
                "badge": f"Renvoi cassé · POINTEUR MORT ({x['tgt_etat']})",
            })

    # 6. Modules avancés (`legalis-verifier` + `houritsu` upcoming)
    if adv_data:
        for x in (adv_data.get("module1_cycles") or {}).get("strict_def_cycles", []):
            records.append({
                "fam": "reference",
                "kind": "CIRCULAR_DEFINITION",
                "proof": "prouvé statique",
                "sev": "MOYENNE",
                "code": _code_label(x["a_code"]),
                "slug": x["a_code"],
                "src_num": x["a_art_num"],
                "src_id": x["a_art_id"],
                "tgt_code": _code_label(x["b_code"]),
                "tgt_num": x["b_art_num"],
                "tgt_id": x["b_art_id"],
                "blame_act": "",
                "age_years": "",
                "title": f"Définition mutuelle circulaire : {x['a_art_num']} ↔ {x['b_art_num']} ({_code_label(x['b_code'])})",
                "detail": f"A→B : {x['a_to_b_snippet']}  |  B→A : {x['b_to_a_snippet']}",
                "badge": "Renvois · DÉFINITION CIRCULAIRE",
            })

        for x in (adv_data.get("module1_dead_code") or {}).get("items", []):
            records.append({
                "fam": "outdated",
                "kind": x["kind"],
                "proof": "prouvé statique",
                "sev": "MOYENNE",
                "code": _code_label(x["code_slug"]),
                "slug": x["code_slug"],
                "src_num": x["art_num"],
                "src_id": x["art_id"],
                "tgt_code": "",
                "tgt_num": f"expiré {x['expired_year']}",
                "tgt_id": "",
                "blame_act": "",
                "age_years": x["years_overdue"],
                "title": f"Art. {x['art_num']} — Disposition temporaire expirée depuis {x['expired_year']} ({x['years_overdue']} ans) encore en VIGUEUR",
                "detail": x["snippet"],
                "badge": f"Texte dépassé · EXPIRÉ ({x['expired_year']})",
            })

        m2 = adv_data.get("module2_upcoming") or {}
        for x in m2.get("upcoming_breaks", []):
            is_od = x["kind"] == "UPCOMING_ORPHAN_DECREE"
            bdate = x["break_date"]
            if bdate == "2222-02-22":
                bdate = "date différée (décret)"
            act_note = f" · Abrogation par : {x['abrogating_act']}" if x.get("abrogating_act") else ""
            records.append({
                "fam": "upcoming",
                "kind": x["kind"],
                "proof": "préventif upcoming",
                "sev": "HAUTE",
                "code": _code_label(x["src_code"]),
                "slug": x["src_code"],
                "src_num": x["src_art_num"],
                "src_id": x["src_art_id"],
                "tgt_code": _code_label(x["tgt_code"]),
                "tgt_num": x["tgt_art_num"],
                "tgt_id": x.get("tgt_art_id", ""),
                "blame_act": x.get("abrogating_act", ""),
                "age_years": "",
                "title": f"[Préventif {bdate}] Art. {x['src_art_num']} → {x['tgt_art_num']} va casser (ABROGE_DIFF sans mise à jour)",
                "detail": x["snippet"] + act_note,
                "badge": "Préventif · FUTUR DÉCRET ZOMBIE" if is_od else "Préventif · FUTURE RUPTURE",
            })

        for x in m2.get("vdiff_broken_refs", []):
            dd = "date différée (décret)" if x.get("date_debut") == "2222-02-22" else x.get("date_debut", "?")
            act_note = f" · Texte futur : {x['source_act']}" if x.get("source_act") else ""
            records.append({
                "fam": "upcoming",
                "kind": "UPCOMING_VIGUEUR_DIFF_BROKEN_REF",
                "proof": "préventif upcoming",
                "sev": "HAUTE",
                "code": _code_label(x["src_code"]),
                "slug": x["src_code"],
                "src_num": x["src_art_num"],
                "src_id": x["src_art_id"],
                "tgt_code": _code_label(x["tgt_code"]),
                "tgt_num": x["tgt_art_num"],
                "tgt_id": "",
                "blame_act": x.get("source_act", ""),
                "age_years": "",
                "title": f"[VIGUEUR_DIFF {dd}] Art. {x['src_art_num']} pointe déjà vers {x['tgt_art_num']} ({x['tgt_etat']} {x['tgt_date_fin']})",
                "detail": x["snippet"] + act_note,
                "badge": "Préventif · FUTUR TEXTE LIEN MORT",
            })

        for x in m2.get("vdiff_quality_faults", []):
            dd = "date différée (décret)" if x.get("date_debut") == "2222-02-22" else x.get("date_debut", "?")
            act_note = f" · Texte futur : {x['source_act']}" if x.get("source_act") else ""
            records.append({
                "fam": "upcoming",
                "kind": x["kind"],
                "proof": "préventif upcoming",
                "sev": "MOYENNE" if "DEFUNCT" in x["kind"] else "FAIBLE",
                "code": _code_label(x["code_slug"]),
                "slug": x["code_slug"],
                "src_num": x["art_num"],
                "src_id": x["art_id"],
                "tgt_code": "",
                "tgt_num": dd,
                "tgt_id": "",
                "blame_act": x.get("source_act", ""),
                "age_years": "",
                "title": f"[VIGUEUR_DIFF {dd}] Art. {x['art_num']} — {x['detail']}",
                "detail": x["snippet"] + act_note,
                "badge": f"Préventif · {x['kind'].replace('UPCOMING_', '')}",
            })

    # 7. Famille `missing_decree` : Baromètre officiel Assemblée nationale × LEGI + Articles gelés 2222-02-22
    if baro_data:
        for x in baro_data.get("confirmed_active_gt2_items", []):
            age_y = x.get("age_years")
            age_str = f"{age_y:.1f} ans" if isinstance(age_y, (int, float)) else "?"
            obs = f" · Obs. : {x['observations']}" if x.get("observations") else ""
            records.append({
                "fam": "missing_decree",
                "kind": "BAROMETRE_DECRET_MANQUANT",
                "proof": "baromètre AN × LEGI",
                "sev": "HAUTE" if (age_y or 0) >= 5.0 else "MOYENNE",
                "code": _code_label(x["matched_code"]),
                "slug": x["matched_code"],
                "src_num": x["matched_art_num"],
                "src_id": x["matched_art_id"],
                "tgt_code": "Loi promulguée",
                "tgt_num": x.get("date_loi", ""),
                "tgt_id": "",
                "loi_id": x.get("loi_id", ""),
                "blame_act": x.get("titre_loi", "")[:120],
                "age_years": age_y if age_y is not None else "",
                "title": f"Art. {x['matched_art_num']} — Décret en attente depuis {age_str} ({x.get('date_loi', '?')})",
                "detail": f"{x.get('objet') or '(objet non précisé)'} · Loi : {x.get('titre_loi', '')[:140]}{obs}",
                "badge": "Décret manquant · EN VIGUEUR",
            })

        for x in baro_data.get("confirmed_dead_items", []):
            age_y = x.get("age_years")
            records.append({
                "fam": "missing_decree",
                "kind": "BAROMETRE_OBSOLETE_ABROGE",
                "proof": "baromètre AN × LEGI",
                "sev": "FAIBLE",
                "code": _code_label(x["matched_code"]),
                "slug": x["matched_code"],
                "src_num": x["matched_art_num"],
                "src_id": "",
                "tgt_code": "",
                "tgt_num": f"{x['confirmed_dead_etat']} {x.get('confirmed_dead_date', '')}",
                "tgt_id": "",
                "loi_id": x.get("loi_id", ""),
                "blame_act": x.get("titre_loi", "")[:120],
                "age_years": age_y if age_y is not None else "",
                "title": f"[Échéancier obsolète] Art. {x['matched_art_num']} affiché « en attente » alors qu'il est {x['confirmed_dead_etat']} ({x.get('confirmed_dead_date', '?')})",
                "detail": f"Mesure du baromètre jamais basculée en « sans objet » : {x.get('objet', '')[:160]} · Loi : {x.get('titre_loi', '')[:120]}",
                "badge": f"Suivi obsolète · DÉJÀ {x['confirmed_dead_etat']}",
            })

    if frozen_data:
        for x in frozen_data.get("items", []):
            oy = x.get("origin_year") or 0
            yf = x.get("years_frozen") or 0
            if oy < 2000 or yf < 2:
                continue
            records.append({
                "fam": "missing_decree",
                "kind": "FROZEN_2222",
                "proof": "gelé LEGI 2222-02-22",
                "sev": "HAUTE" if (x.get("is_legislative") and yf >= 5) else "MOYENNE",
                "code": _code_label(x["code_slug"]),
                "slug": x["code_slug"],
                "src_num": x["art_num"],
                "src_id": x["art_id"],
                "tgt_code": "",
                "tgt_num": f"gelé depuis {oy} ({yf} ans)",
                "tgt_id": "",
                "blame_act": x.get("source_act", ""),
                "age_years": yf,
                "title": f"[Gelé 2222-02-22 · {yf} ans] Art. {x['art_num']} jamais entré en vigueur ({x.get('reason', '')})",
                "detail": f"{x.get('snippet', '')} · Acte d'origine : {x.get('source_act', '?')}",
                "badge": f"Loi gelée 2222 · ({oy})",
            })

    # 8. Famille `tnc` : Textes non codifiés en vigueur (Lois, ordonnances & décrets hors codes — DILA LEGI TNC)
    if tnc_data:
        tnc_dangling = tnc_data.get("dangling_to_code_loi_ord_decret", [])
        # Prioriser toutes les LOI / LOI_ORGANIQUE / ORDONNANCE + top récents DECRET (plafond 1 200 pour garder le HTML fluide)
        for x in tnc_dangling[:1200]:
            nat = x.get("tnc_nature", "TEXTE")
            dt = (x.get("tnc_date") or "")[:10]
            titre = x.get("tnc_titre") or f"{nat} {x.get('tnc_num', '')}"
            records.append({
                "fam": "tnc",
                "kind": f"TNC_DANGLING_{nat}",
                "proof": "TNC hors codes (0 €)",
                "sev": "HAUTE" if nat in ("LOI", "LOI_ORGANIQUE", "ORDONNANCE") else "MOYENNE",
                "code": f"Hors codes · {nat}",
                "slug": f"tnc_{nat.lower()}",
                "src_num": f"Art. {x.get('art_num') or '?'} ({titre[:62]})",
                "src_id": x.get("art_id", ""),
                "src_type": "loda",
                "tgt_code": x.get("tgt_code_label", x.get("tgt_code", "")),
                "tgt_num": f"{(x.get('tgt_art_num') or '').upper()} ({x.get('tgt_etat', '')} {x.get('tgt_date_fin', '')})",
                "tgt_id": "",
                "blame_act": titre[:120],
                "age_years": "",
                "title": f"[{nat} {dt[:4]}] {titre[:88]} (art. {x.get('art_num') or '?'}) → {(x.get('tgt_art_num') or '').upper()} du {x.get('tgt_code_label', '')} ({x.get('tgt_etat', '')} {x.get('tgt_date_fin', '')})",
                "detail": x.get("snippet", ""),
                "badge": f"Hors codes · {nat} → {x.get('tgt_etat', 'ABROGE')}",
            })
        for x in tnc_data.get("dup_words", [])[:200]:
            nat = x.get("tnc_nature", "TEXTE")
            titre = x.get("tnc_titre") or nat
            records.append({
                "fam": "tnc",
                "kind": "TNC_DUPLICATE_WORD",
                "proof": "TNC hors codes (0 €)",
                "sev": "FAIBLE",
                "code": f"Hors codes · {nat}",
                "slug": f"tnc_{nat.lower()}",
                "src_num": f"Art. {x.get('art_num') or '?'} ({titre[:62]})",
                "src_id": x.get("art_id", ""),
                "src_type": "loda",
                "tgt_code": "",
                "tgt_num": x.get("match", ""),
                "tgt_id": "",
                "blame_act": titre[:120],
                "age_years": "",
                "title": f"[{nat}] {titre[:88]} (art. {x.get('art_num') or '?'}) — Mot doublé : « {x.get('match', '')} »",
                "detail": x.get("snippet", ""),
                "badge": "Hors codes · MOT DOUBLÉ",
            })
        for x in tnc_data.get("unbalanced_guill", [])[:100]:
            nat = x.get("tnc_nature", "TEXTE")
            titre = x.get("tnc_titre") or nat
            records.append({
                "fam": "tnc",
                "kind": "TNC_UNBALANCED_GUILLEMETS",
                "proof": "TNC hors codes (0 €)",
                "sev": "FAIBLE",
                "code": f"Hors codes · {nat}",
                "slug": f"tnc_{nat.lower()}",
                "src_num": f"Art. {x.get('art_num') or '?'} ({titre[:62]})",
                "src_id": x.get("art_id", ""),
                "src_type": "loda",
                "tgt_code": "",
                "tgt_num": x.get("detail", ""),
                "tgt_id": "",
                "blame_act": titre[:120],
                "age_years": "",
                "title": f"[{nat}] {titre[:88]} (art. {x.get('art_num') or '?'}) — Guillemets déséquilibrés ({x.get('detail', '')})",
                "detail": x.get("snippet", ""),
                "badge": "Hors codes · GUILLEMETS",
            })

    # 9. Famille `kali` : Conventions collectives nationales étendues (KALI / IDCC — DILA Open Data)
    if kali_data:
        kali_eten = [x for x in kali_data.get("dangling_sample", []) if x.get("art_etat") == "VIGUEUR_ETEN"]
        for x in kali_eten[:1000]:
            idcc = x.get("idcc") or "?"
            dt = (x.get("text_date") or "")[:10]
            ctitre = x.get("cont_titre") or f"Convention collective IDCC {idcc}"
            records.append({
                "fam": "kali",
                "kind": "KALI_ETEN_DANGLING",
                "proof": "KALI étendu (0 €)",
                "sev": "HAUTE" if (dt[:4].isdigit() and int(dt[:4]) >= 2020) else "MOYENNE",
                "code": f"KALI · IDCC {idcc}" if x.get("idcc") else "KALI · Accord national",
                "slug": f"kali_idcc_{idcc}",
                "src_num": f"Art. {x.get('art_num') or '?'} (IDCC {idcc})",
                "src_id": x.get("art_id", ""),
                "src_type": "kali",
                "tgt_code": x.get("tgt_code_label", x.get("tgt_code", "")),
                "tgt_num": f"{(x.get('tgt_art_num') or '').upper()} ({x.get('tgt_etat', '')} {x.get('tgt_date_fin', '')})",
                "tgt_id": "",
                "blame_act": ctitre[:120],
                "age_years": "",
                "title": f"[IDCC {idcc} · {dt[:4] or '?'}] {ctitre[:78]} (art. {x.get('art_num') or '?'}) → {(x.get('tgt_art_num') or '').upper()} du {x.get('tgt_code_label', '')} ({x.get('tgt_etat', '')} {x.get('tgt_date_fin', '')})",
                "detail": x.get("snippet", ""),
                "badge": f"Convention étendue · {x.get('tgt_etat', 'ABROGE')}",
            })

    by_fam = Counter(r["fam"] for r in records)
    by_code = Counter(r["code"] for r in records)
    by_kind = Counter(r["kind"] for r in records)

    meta_summary = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "codes_scanned": codes_scanned,
        "vigueur_articles_scanned": vigueur_scanned,
        "total_faults": len(records),
        "by_family": dict(by_fam),
        "by_kind": dict(by_kind.most_common(30)),
        "top_defunct_institutions": top_defunct,
        "top_codes": by_code.most_common(15),
    }

    out_summary.parent.mkdir(parents=True, exist_ok=True)
    out_summary.write_text(json.dumps(meta_summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # Export CSV ouvert complet (`data/linter_faults.csv`)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    csv_fields = ["fam", "kind", "proof", "sev", "slug", "code", "src_num", "src_id", "tgt_code", "tgt_num", "tgt_id", "blame_act", "age_years", "title", "detail"]
    with out_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(records)

    # Export synthèse ouverte des 3 modules avancés (`data/advanced_audit_summary.json`)
    if adv_data:
        adv_summary = {
            "generated_at": adv_data.get("generated_at", ""),
            "snapshot_date": adv_data.get("snapshot_date", ""),
            "cycles_stats": (adv_data.get("module1_cycles") or {}).get("stats", {}),
            "dead_code_count": (adv_data.get("module1_dead_code") or {}).get("count", 0),
            "dead_code_by_kind": (adv_data.get("module1_dead_code") or {}).get("by_kind", {}),
            "upcoming_stats": (adv_data.get("module2_upcoming") or {}).get("stats", {}),
            "git_blame_stats": (adv_data.get("module3_git_blame") or {}).get("stats", {}),
            "top_offending_acts": (adv_data.get("module3_git_blame") or {}).get("top_offending_acts", [])[:20],
            "timeline_by_year": (adv_data.get("module3_git_blame") or {}).get("timeline_by_year", []),
            "barometre_stats": {
                "lois_total": baro_data.get("lois_total", 0),
                "mesures_total": baro_data.get("mesures_total", 0),
                "pending_total": baro_data.get("pending_total", 0),
                "pending_gt_2y": baro_data.get("pending_gt_2y", 0),
                "pending_gt_5y": baro_data.get("pending_gt_5y", 0),
                "confirmed_active_gt2": baro_data.get("confirmed_active_gt2", 0),
                "confirmed_active_gt5": baro_data.get("confirmed_active_gt5", 0),
                "codified_confirmed_abroge": baro_data.get("codified_confirmed_abroge", 0),
                "frozen_2222_total": frozen_data.get("total_frozen_2222", 0),
                "frozen_2222_gt_2y": frozen_data.get("frozen_gt_2y", 0),
            } if baro_data else {},
        }
        out_adv_summary.parent.mkdir(parents=True, exist_ok=True)
        out_adv_summary.write_text(json.dumps(adv_summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # Panneau HTML Archéologie git blame + Graphe & Upcoming
    m1_stats = (adv_data.get("module1_cycles") or {}).get("stats", {})
    m1_dc = (adv_data.get("module1_dead_code") or {}).get("count", 0)
    m2_stats = (adv_data.get("module2_upcoming") or {}).get("stats", {})
    m3_stats = (adv_data.get("module3_git_blame") or {}).get("stats", {})
    top_acts = (adv_data.get("module3_git_blame") or {}).get("top_offending_acts", [])[:8]
    max_act = top_acts[0]["broken_links_created"] if top_acts else 1
    blame_bars_html = "\n".join(
        f'<div class="bar-row"><span class="bar-lbl" title="{a["sample_label"]}">{a["act_key"][:34]}</span>'
        f'<div class="bar-track"><div class="bar-fill" style="width:{a["broken_links_created"]*100/max_act:.1f}%;background:linear-gradient(90deg,#b91c1c,#f97316)"></div></div>'
        f'<span class="bar-val">{a["broken_links_created"]}</span></div>'
        for a in top_acts
    )
    adv_panels_html = ""
    if adv_data:
        adv_panels_html = f"""
  <div class="grid2">
    <div class="panel">
      <h3>Archéologie (« git blame ») — Top 8 textes sources de liens cassés</h3>
      {blame_bars_html}
      <p style="font-size:12px;color:var(--muted);margin:10px 0 0">
        <b>{m3_stats.get('attribution_rate_pct', 0)} %</b> attribués à leur acte exact ({m3_stats.get('distinct_offending_acts', 0)} textes) ·
        Âge moyen : <b>{m3_stats.get('mean_bug_age_years', 0)} ans</b> (médiane {m3_stats.get('median_bug_age_years', 0)} ans · {m3_stats.get('bugs_older_than_10y', 0):,} bugs &gt; 10 ans)
      </p>
    </div>
    <div class="panel">
      <h3>Audit préventif « upcoming » &amp; Graphe des renvois (<code>legalis</code> / <code>houritsu</code>)</h3>
      <div style="font-size:13px;line-height:1.75;color:#1e293b">
        <div>⏳ <b>Branche <code>upcoming</code></b> : <b>{m2_stats.get('vigueur_diff_scanned', 0):,}</b> <code>VIGUEUR_DIFF</code> &amp; <b>{m2_stats.get('abroge_diff_scanned', 0):,}</b> <code>ABROGE_DIFF</code> scannés</div>
        <div>🚨 <b>{m2_stats.get('upcoming_link_breaks', 0)}</b> ruptures futures programmées (dont <b>{m2_stats.get('upcoming_orphan_decrees', 0)}</b> futurs décrets zombies) · <b>{m2_stats.get('upcoming_vdiff_broken_refs', 0)}</b> liens déjà morts en <code>VIGUEUR_DIFF</code> · <b>{m2_stats.get('upcoming_vdiff_quality_faults', 0)}</b> défauts qualité futurs</div>
        <div>🕸️ <b>Graphe actif</b> : <b>{m1_stats.get('nodes_with_out_edges', 0):,}</b> nœuds · <b>{m1_stats.get('total_active_edges', 0):,}</b> liens · <b>{m1_stats.get('total_sccs', 0):,}</b> cycles SCC · <b>{m1_stats.get('strict_circular_definitions_2', 0)}</b> définitions mutuelles strictes</div>
        <div>🪦 <b>Dead code législatif</b> : <b>{m1_dc}</b> dispositions temporaires/expérimentales expirées (≤ 2023) encore en <code>VIGUEUR</code></div>
      </div>
    </div>
  </div>"""
    if baro_data:
        top_laws = baro_data.get("top_pending_laws_gt2y", [])[:6]
        max_l = top_laws[0]["missing_count"] if top_laws else 1
        law_bars_html = "\n".join(
            f'<div class="bar-row"><span class="bar-lbl" title="{l["titre"]}">{l["date_loi"][:4]} · {l["titre"][:30]}</span>'
            f'<div class="bar-track"><div class="bar-fill" style="width:{l["missing_count"]*100/max_l:.1f}%;background:linear-gradient(90deg,#be185d,#ec4899)"></div></div>'
            f'<span class="bar-val">{l["missing_count"]}/{l["total_expected"]}</span></div>'
            for l in top_laws
        )
        adv_panels_html += f"""
  <div class="grid2">
    <div class="panel">
      <h3>Décrets manquants — Top 6 lois (≥ 2 ans, Baromètre AN)</h3>
      {law_bars_html}
      <p style="font-size:12px;color:var(--muted);margin:10px 0 0">
        Source : <b>Baromètre officiel Assemblée nationale / LexImpact / DILA</b> (au 3 déc. 2026 · {baro_data.get('lois_total', 0):,} lois, {baro_data.get('mesures_total', 0):,} mesures).
      </p>
    </div>
    <div class="panel">
      <h3>Croisement Baromètre AN × LEGI <code>VIGUEUR</code> &amp; Lois gelées (<code>2222-02-22</code>)</h3>
      <div style="font-size:13px;line-height:1.75;color:#1e293b">
        <div>📜 <b>{baro_data.get('pending_total', 0):,}</b> décrets officiellement « en attente d'application » (<b>{baro_data.get('pending_gt_2y', 0):,}</b> ≥ 2 ans · <b>{baro_data.get('pending_gt_5y', 0):,}</b> ≥ 5 ans)</div>
        <div>✅ <b>{baro_data.get('confirmed_active_gt2', 0)}</b> articles codifiés confirmés <b>toujours en <code>VIGUEUR</code></b> sans décret depuis ≥ 2 ans (<b>{baro_data.get('confirmed_active_gt5', 0)}</b> depuis ≥ 5 ans)</div>
        <div>🧹 <b>{baro_data.get('codified_confirmed_abroge', 0)}</b> mesures du baromètre encore « en attente » dont l'article LEGI est déjà <b>abrogé</b> (échéancier non basculé en « sans objet »)</div>
        <div>❄️ <b>{frozen_data.get('total_frozen_2222', 0)}</b> articles gelés au <code>2222-02-22</code> dans LEGI (dont <b>{frozen_data.get('frozen_gt_2y', 0)}</b> depuis ≥ 2 ans) · <i>Note : vérifier ponctuellement les lois anciennes dont un décret a pu paraître sans rattachement dans l'échéancier.</i></div>
      </div>
    </div>
  </div>"""

    if tnc_data or kali_data:
        ts = tnc_data.get("summary", {}) if tnc_data else {}
        ks = kali_data.get("summary", {}) if kali_data else {}
        top_idcc = ks.get("top_idccs_with_broken_refs", [])[:6]
        max_idcc = top_idcc[0][1] if top_idcc else 1
        idcc_bars_html = "\n".join(
            f'<div class="bar-row"><span class="bar-lbl" title="{lbl}">{lbl[:34]}</span>'
            f'<div class="bar-track"><div class="bar-fill" style="width:{val*100/max_idcc:.1f}%;background:linear-gradient(90deg,#0369a1,#0284c7)"></div></div>'
            f'<span class="bar-val">{val}</span></div>'
            for lbl, val in top_idcc
        )
        tnc_nat = ts.get("dangling_tnc_to_code_by_nature", {})
        adv_panels_html += f"""
  <div class="grid2">
    <div class="panel">
      <h3>Hors codes — Textes non codifiés en vigueur (<code>TNC_en_vigueur</code>)</h3>
      <div style="font-size:13px;line-height:1.75;color:#1e293b">
        <div>📚 <b>{ts.get('tnc_distinct_texts', 0):,}</b> textes non codifiés en vigueur scannés (<b>{ts.get('tnc_vigueur_articles', 0):,}</b> articles <code>VIGUEUR</code> · lois 1881/1901/1965/1978/1986/1989, ordonnances, décrets autonomes, arrêtés)</div>
        <div>🔗 <b>{ts.get('active_tnc_citations_to_69_codes', 0):,}</b> citations actives vers les 69 codes · <b>{ts.get('dangling_tnc_to_code_total', 0):,}</b> renvois cassés vers des articles abrogés (dont <b>{tnc_nat.get('LOI', 0):,}</b> lois, <b>{tnc_nat.get('ORDONNANCE', 0):,}</b> ordonnances, <b>{tnc_nat.get('DECRET', 0):,}</b> décrets, <b>{tnc_nat.get('ARRETE', 0):,}</b> arrêtés)</div>
        <div>🏛️ <b>{ts.get('defunct_institutions_total', 0):,}</b> mentions d'institutions supprimées · <b>{ts.get('francs_permanent_loi_ord_decret', 0):,}</b> montants en francs hors budgets annuels · <b>{ts.get('dup_words_loi_ord_decret', 0)}</b> mots doublés &amp; <b>{ts.get('unbalanced_guill_loi_ord_decret', 0)}</b> guillemets rompus</div>
        <div style="font-size:12px;color:var(--muted);margin-top:4px">Exemples phares vérifiés : Loi 1989 baux d'habitation art. 23 → CCH L. 125-2-2 (abrogé 2021) ; Loi 1978 Informatique &amp; Libertés art. 77 (« des des ») ; Décret 1967 copropriété art. 42-3 (« de de »). Export : <code>data/tnc_audit_summary.json</code></div>
      </div>
    </div>
    <div class="panel">
      <h3>Conventions collectives nationales (<code>KALI</code> — {ks.get('distinct_idccs', 0)} IDCC)</h3>
      {idcc_bars_html}
      <p style="font-size:12px;color:var(--muted);margin:10px 0 0">
        <b>{ks.get('kali_vigueur_articles', 0):,}</b> articles en vigueur (<b>{ks.get('kali_vigueur_eten_articles', 0):,}</b> étendus) ·
        <b>{ks.get('dangling_kali_to_code_total', 0):,}</b> renvois cassés vers les 69 codes (dont <b>{ks.get('dangling_kali_vigueur_eten', 0):,}</b> obligatoires par arrêté d'extension, y compris des accords signés en 2026) ·
        <b>{ks.get('defunct_institutions_total', 0):,}</b> institutions supprimées (Pôle emploi, DIRECCTE, ANPE, ASSEDIC…). Export : <code>data/kali_audit_summary.json</code>
      </p>
    </div>
  </div>"""

    data_json = json.dumps(records, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    today = datetime.now().strftime("%Y-%m-%d %H:%M")

    # Barres SVG légères pour le Top 8 codes
    top8 = by_code.most_common(8)
    max_c = top8[0][1] if top8 else 1
    bars_html = "\n".join(
        f'<div class="bar-row"><span class="bar-lbl">{c[:36]}</span>'
        f'<div class="bar-track"><div class="bar-fill" style="width:{v*100/max_c:.1f}%"></div></div>'
        f'<span class="bar-val">{v:,}</span></div>'
        for c, v in top8
    )

    inst_pills = " ".join(
        f'<span class="pill">{k} <b>{v}</b></span>'
        for k, v in top_defunct[:10]
    )

    html_doc = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<title>Erreurs objectives dans les codes français — Audit apolitique (69 codes)</title>
<style>
  :root {{ --bg:#f8fafc; --card:#ffffff; --ink:#0f172a; --muted:#475569; --border:#e2e8f0;
           --purple:#6d28d9; --red:#b91c1c; --amber:#b45309; --teal:#0f766e; --blue:#1d4ed8; --slate:#334155; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--ink); }}
  header {{ background:#0f172a; color:#fff; padding:20px 28px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; }}
  header h1 {{ margin:0 0 6px; font-size:20px; }}
  header p {{ margin:0; color:#cbd5e1; font-size:13px; }}
  .nav-btn {{ display:inline-block; padding:8px 14px; border-radius:8px; background:#1e293b; color:#e2e8f0; text-decoration:none; font-size:13px; border:1px solid #334155; }}
  .nav-btn:hover {{ background:#334155; }}
  main {{ max-width:1400px; margin:20px auto; padding:0 20px 40px; }}
  .intro {{ background:#eef2ff; border-left:4px solid var(--blue); padding:12px 16px; border-radius:8px; font-size:13.5px; line-height:1.45; margin-bottom:16px; }}
  .grid2 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:14px; margin-bottom:16px; }}
  .panel {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }}
  .panel h3 {{ margin:0 0 10px; font-size:13.5px; color:var(--slate); text-transform:uppercase; letter-spacing:0.03em; }}
  .bar-row {{ display:grid; grid-template-columns:210px 1fr 48px; align-items:center; gap:8px; margin-bottom:5px; font-size:12px; }}
  .bar-lbl {{ white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:var(--ink); }}
  .bar-track {{ height:8px; background:#e2e8f0; border-radius:999px; overflow:hidden; }}
  .bar-fill {{ height:100%; background:linear-gradient(90deg,#1d4ed8,#6d28d9); border-radius:999px; }}
  .bar-val {{ text-align:right; font-weight:700; color:var(--slate); }}
  .pill {{ display:inline-block; padding:3px 9px; margin:3px 4px 3px 0; border-radius:999px; background:#f1f5f9; border:1px solid #cbd5e1; font-size:12px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(175px,1fr)); gap:12px; margin-bottom:16px; }}
  .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px; }}
  .kpi .lbl {{ font-size:12px; color:var(--muted); }}
  .kpi .val {{ font-size:22px; font-weight:700; margin-top:4px; }}
  .filters {{ display:flex; flex-wrap:wrap; gap:10px; background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px; margin-bottom:16px; }}
  .filters input, .filters select {{ padding:8px 10px; border:1px solid #cbd5e1; border-radius:6px; font-size:13px; }}
  .filters input {{ flex:1 1 250px; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; }}
  .b-logic {{ background:#ede9fe; color:var(--purple); }}
  .b-reference {{ background:#fee2e2; color:var(--red); }}
  .b-outdated {{ background:#ccfbf1; color:var(--teal); }}
  .b-numbering {{ background:#dbeafe; color:var(--blue); }}
  .b-wording {{ background:#fef3c7; color:var(--amber); }}
  .b-upcoming {{ background:#ffedd5; color:#c2410c; }}
  .b-missing_decree {{ background:#fce7f3; color:#be185d; }}
  .b-tnc {{ background:#dcfce7; color:#166534; }}
  .b-kali {{ background:#e0f2fe; color:#0369a1; }}
  .tag {{ display:inline-block; padding:2px 7px; margin:1px 3px 1px 0; border-radius:4px; background:#e2e8f0; font-size:11px; color:#334155; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px 16px; margin-bottom:10px; }}
  .card-head {{ display:flex; justify-content:space-between; align-items:flex-start; gap:10px; flex-wrap:wrap; }}
  .card-title {{ font-weight:700; font-size:14.5px; }}
  .meta {{ font-size:12px; color:var(--muted); margin:4px 0 8px; }}
  .detail {{ font-size:13.5px; line-height:1.45; color:#1e293b; background:#f8fafc; border-left:3px solid #cbd5e1; padding:8px 10px; border-radius:4px; }}
  .links {{ margin-top:8px; font-size:12px; display:flex; gap:12px; flex-wrap:wrap; }}
  .links a {{ color:var(--blue); text-decoration:none; font-weight:600; }}
  .links a:hover {{ text-decoration:underline; }}
  .pager {{ display:flex; gap:10px; align-items:center; justify-content:center; margin-top:16px; }}
  button {{ padding:6px 12px; border:1px solid #cbd5e1; border-radius:6px; background:#fff; cursor:pointer; }}
  button:disabled {{ opacity:0.4; cursor:default; }}
</style>
</head>
<body>
<header>
  <div>
    <h1><span style="display:inline-block;font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:3px 9px;border-radius:999px;background:#065f46;color:#a7f3d0;vertical-align:middle;margin-right:8px">Volet apolitique · Erreurs à corriger</span>Erreurs objectives dans les codes français</h1>
    <p>Généré le {today} · {codes_scanned} codes officiels ({vigueur_scanned:,} articles en vigueur) · Audit technique, neutre et 100 % vérifiable sur Légifrance</p>
  </div>
  <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <a class="nav-btn" style="background:#064e3b;border-color:#10b981;color:#d1fae5" href="proofs.html">📐 Contradictions &amp; vides (Apolitique)</a>
    <a class="nav-btn" style="background:#064e3b;border-color:#10b981;color:#d1fae5" href="axioms.html">⚖️ Flou &amp; contentieux (Apolitique)</a>
    <a class="nav-btn" style="background:#064e3b;border-color:#10b981;color:#d1fae5" href="ig2.html">🏛️ IG 2.0 &amp; RegData (Apolitique)</a>
    <a class="nav-btn" style="background:#7c2d12;border-color:#ea580c;color:#fed7aa" href="index.html">✂️ Simplification libérale (Propositions)</a>
  </div>
</header>
<main>
  <div class="intro" style="background:#ecfdf5;border-left-color:#059669">
    <b>Volet strictement apolitique (erreurs objectives à corriger) :</b> cet outil recense uniquement des anomalies techniques vérifiables sur les <b>69 codes officiels</b>, les <b>textes non codifiés en vigueur</b> (<code>TNC_en_vigueur</code>), les <b>conventions collectives nationales</b> (<code>KALI</code>) et le <b>Baromètre Assemblée nationale</b> (100 % Open Data officiel DILA / AN), sans aucune orientation politique — indépendamment du volet <a href="index.html" style="color:#9a3412;font-weight:600">Simplification libérale (Propositions)</a>.
    Les anomalies sont regroupées en <b>9 catégories claires</b> : <b>Renvois cassés &amp; cycles</b>, <b>Futures ruptures avant entrée en vigueur</b>, <b>Décrets manquants &amp; lois gelées</b>, <b>Textes non codifiés (hors codes)</b>, <b>Conventions collectives (KALI / IDCC)</b>, <b>Textes dépassés</b>, <b>Coquilles rédactionnelles</b>, <b>Numérotation interne</b> et <b>Désynchronisations loi / décret</b>.
  </div>
  <div class="kpis" id="kpis"></div>
  <div class="grid2">
    <div class="panel">
      <h3>Top 8 des codes les plus touchés</h3>
      {bars_html}
    </div>
    <div class="panel">
      <h3>Institutions officiellement supprimées encore citées</h3>
      <div style="line-height:1.8">{inst_pills}</div>
      <p style="font-size:12px;color:var(--muted);margin:10px 0 0">Hors contextes historiques (« ancien », « remplacé par », « antérieurement au »…) · Export brut : <code>data/linter_faults.csv</code></p>
    </div>
  </div>
  {adv_panels_html}
  <div class="filters">
    <input id="q" type="search" placeholder="Rechercher un article, un texte blame (ex. 2007-329, 2025-1247, DIRECCTE, de de)..." />
    <select id="fFam">
      <option value="">Toutes les catégories d'erreurs (9)</option>
      <option value="reference">Renvois cassés, décrets zombies &amp; cycles ({by_fam.get('reference',0):,})</option>
      <option value="upcoming">Futures ruptures avant entrée en vigueur ({by_fam.get('upcoming',0)})</option>
      <option value="missing_decree">Décrets manquants &amp; lois gelées — Baromètre AN × LEGI ({by_fam.get('missing_decree',0)})</option>
      <option value="tnc">Textes non codifiés en vigueur — Lois / Ord. / Décrets hors codes ({by_fam.get('tnc',0):,})</option>
      <option value="kali">Conventions collectives nationales étendues — KALI / IDCC ({by_fam.get('kali',0):,})</option>
      <option value="outdated">Textes dépassés — institutions, francs &amp; expirés ({by_fam.get('outdated',0)})</option>
      <option value="wording">Coquilles rédactionnelles — mots doublés &amp; guillemets ({by_fam.get('wording',0)})</option>
      <option value="numbering">Erreurs de numérotation interne — doublons / sauts ({by_fam.get('numbering',0)})</option>
      <option value="logic">Désynchronisations loi / décret certifiées ({by_fam.get('logic',0)})</option>
    </select>
    <select id="fCode"><option value="">Tous les corpus ({len(by_code)})</option></select>
    <select id="fProof">
      <option value="">Tous niveaux de preuve</option>
      <option value="certifié Opus 5.5">Certifié Opus 5.5 (contre-expertise)</option>
      <option value="prouvé statique">Prouvé statique (0 €)</option>
      <option value="préventif upcoming">Préventif upcoming (0 €)</option>
      <option value="baromètre AN × LEGI">Baromètre AN × LEGI (officiel)</option>
      <option value="gelé LEGI 2222-02-22">Gelé LEGI 2222-02-22 (officiel)</option>
      <option value="TNC hors codes (0 €)">TNC hors codes (0 €)</option>
      <option value="KALI étendu (0 €)">KALI étendu (0 €)</option>
      <option value="mécanique">Mécanique (0 €)</option>
    </select>
    <select id="fSev">
      <option value="">Toutes sévérités</option>
      <option value="HAUTE">Haute</option>
      <option value="MOYENNE">Moyenne</option>
      <option value="FAIBLE">Faible</option>
    </select>
  </div>
  <div id="count" class="meta"></div>
  <div id="list"></div>
  <div class="pager">
    <button id="prev">← Précédent</button>
    <span id="pageInfo" class="meta"></span>
    <button id="next">Suivant →</button>
  </div>
</main>
<script>
const DATA = {data_json};
const PAGE_SIZE = 40;
let page = 1;
let filtered = DATA;

const fCode = document.getElementById('fCode');
[...new Set(DATA.map(d => d.code))].sort().forEach(c => {{
  const o = document.createElement('option'); o.value = c; o.textContent = c; fCode.appendChild(o);
}});

function esc(s) {{ return String(s||'').replace(/[&<>"]/g, m => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[m])); }}
function legiUrl(id, srcType) {{
  if (!id) return '';
  if (srcType === 'kali' || String(id).startsWith('KALI')) return 'https://www.legifrance.gouv.fr/conv_coll/id/' + encodeURIComponent(id);
  if (srcType === 'loda') return 'https://www.legifrance.gouv.fr/loda/article_lc/' + encodeURIComponent(id);
  return 'https://www.legifrance.gouv.fr/codes/article_lc/' + encodeURIComponent(id);
}}

function renderKpis(rows) {{
  const cL = rows.filter(r => r.fam === 'logic').length;
  const cR = rows.filter(r => r.fam === 'reference').length;
  const cO = rows.filter(r => r.fam === 'outdated').length;
  const cN = rows.filter(r => r.fam === 'numbering').length;
  const cW = rows.filter(r => r.fam === 'wording').length;
  const cU = rows.filter(r => r.fam === 'upcoming').length;
  const cM = rows.filter(r => r.fam === 'missing_decree').length;
  const cT = rows.filter(r => r.fam === 'tnc').length;
  const cK = rows.filter(r => r.fam === 'kali').length;
  document.getElementById('kpis').innerHTML = `
    <div class="kpi"><div class="lbl">Erreurs affichées</div><div class="val">${{rows.length.toLocaleString('fr-FR')}}</div></div>
    <div class="kpi"><div class="lbl">Renvois cassés (69 codes)</div><div class="val" style="color:var(--red)">${{cR.toLocaleString('fr-FR')}}</div></div>
    <div class="kpi"><div class="lbl">Hors codes (TNC)</div><div class="val" style="color:#166534">${{cT.toLocaleString('fr-FR')}}</div></div>
    <div class="kpi"><div class="lbl">Conventions (KALI étendues)</div><div class="val" style="color:#0369a1">${{cK.toLocaleString('fr-FR')}}</div></div>
    <div class="kpi"><div class="lbl">Futures ruptures (préventif)</div><div class="val" style="color:#c2410c">${{cU}}</div></div>
    <div class="kpi"><div class="lbl">Décrets manquants / gelés</div><div class="val" style="color:#be185d">${{cM}}</div></div>
    <div class="kpi"><div class="lbl">Textes dépassés / expirés</div><div class="val" style="color:var(--teal)">${{cO}}</div></div>
    <div class="kpi"><div class="lbl">Coquilles &amp; numérotation</div><div class="val" style="color:var(--amber)">${{cW + cN}}</div></div>
    <div class="kpi"><div class="lbl">Désynchros loi / décret</div><div class="val" style="color:var(--purple)">${{cL}}</div></div>
  `;
}}

function render() {{
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  page = Math.min(page, totalPages);
  const slice = filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
  document.getElementById('count').textContent = `${{filtered.length.toLocaleString('fr-FR')}} anomalies filtrées`;
  document.getElementById('pageInfo').textContent = `Page ${{page}} / ${{totalPages}}`;
  document.getElementById('prev').disabled = page <= 1;
  document.getElementById('next').disabled = page >= totalPages;

  document.getElementById('list').innerHTML = slice.map(r => `
    <div class="card">
      <div class="card-head">
        <div class="card-title">${{esc(r.title)}}</div>
        <div>
          <span class="badge b-${{esc(r.fam)}}">${{esc(r.badge)}}</span>
          <span class="tag">${{esc(r.proof)}}</span>
          <span class="tag">Sévérité : ${{esc(r.sev)}}</span>
        </div>
      </div>
      <div class="meta"><b>${{esc(r.code)}}</b> · Article : <code>${{esc(r.src_num)}}</code> (${{esc(r.src_id)}})${{r.tgt_code ? ' · Cible : ' + esc(r.tgt_code) + ' <code>' + esc(r.tgt_num) + '</code>' : ''}}</div>
      <div class="detail">${{esc(r.detail)}}</div>
      <div class="links">
        ${{r.src_id ? `<a href="${{legiUrl(r.src_id, r.src_type)}}" target="_blank" rel="noopener">↗ Voir ${{esc(r.src_num)}} sur Légifrance</a>` : ''}}
        ${{r.tgt_id ? `<a href="${{legiUrl(r.tgt_id, '')}}" target="_blank" rel="noopener">↗ Voir ${{esc(r.tgt_num)}} sur Légifrance</a>` : ''}}
        ${{r.loi_id ? `<a href="https://www.legifrance.gouv.fr/jorf/id/${{encodeURIComponent(r.loi_id)}}" target="_blank" rel="noopener">↗ Voir la loi (${{esc(r.loi_id)}}) sur Légifrance</a>` : ''}}
      </div>
    </div>
  `).join('');
}}

function applyFilters() {{
  const q = document.getElementById('q').value.trim().toLowerCase();
  const fam = document.getElementById('fFam').value;
  const c = fCode.value;
  const pr = document.getElementById('fProof').value;
  const sv = document.getElementById('fSev').value;
  filtered = DATA.filter(r =>
    (!fam || r.fam === fam) &&
    (!c || r.code === c) &&
    (!pr || r.proof === pr) &&
    (!sv || r.sev === sv) &&
    (!q || (r.title + ' ' + r.detail + ' ' + r.code + ' ' + r.src_num + ' ' + r.tgt_num + ' ' + r.tgt_code + ' ' + r.badge + ' ' + (r.blame_act||'')).toLowerCase().includes(q))
  );
  page = 1;
  renderKpis(filtered);
  render();
}}

['q','fFam','fCode','fProof','fSev'].forEach(id => document.getElementById(id).addEventListener('input', applyFilters));
document.getElementById('prev').onclick = () => {{ if (page > 1) {{ page--; render(); }} }};
document.getElementById('next').onclick = () => {{ page++; render(); }};
applyFilters();
</script>
</body>
</html>"""

    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html_doc, encoding="utf-8")
    return meta_summary


if __name__ == "__main__":
    res = build_linter_dashboard()
    print(
        f"Compilateur LEGI (5 familles) généré : {OUT_HTML} ({OUT_HTML.stat().st_size/1024:.0f} Ko) + {OUT_CSV.name} | "
        f"Total={res['total_faults']:,} | par famille={res['by_family']}"
    )
