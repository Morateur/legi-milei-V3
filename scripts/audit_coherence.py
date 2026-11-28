#!/usr/bin/env python3
"""
Audit indépendant de cohérence juridique (V3.1) sur `data/classifications_v2.csv`.

Fonctionne sans dépendance externe (`csv` stdlib uniquement) et sans le snapshot LEGI (7 Go),
afin que tout auditeur externe puisse vérifier en 1 seconde la cohérence du CSV publié :
  1. Absence de véhicules/drapeaux obsolètes V3.0 (DECRET_CE, DECRET_SIMPLE, DECRET_POSSIBLE, ABROGE)
  2. Absence de contradictions internes (INDISPENSABLE+ABROGER, CONSERVER+vehicule!=AUCUN)
  3. Contrôle indépendant des « décrets captifs » (sections DECRET_AUTONOME partageant un préfixe
     de chapitre avec un article L. actif du même code, hors coquilles transitoires caduques)
  4. Présence de la base législative L. liée sur les LOI_PUIS_DECRET et DECRET_APPLICATION_ALLEGEMENT
"""
from __future__ import annotations
import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import re
import sys

CHAPTER_RE = re.compile(r"\b[LRDA]\.?\s*(\d{2}-\d{2}|\d{1,4})(?=[-\sA-Z]|$)", re.IGNORECASE)
LEG_NATURE_RE = re.compile(r"Législative|\bL\.", re.IGNORECASE)
DEAD_SHELL_RE = re.compile(
    r"(période transitoire (close|expirée)|dispositions? transitoires? (expirée|visant des prestations antérieures)|"
    r"purs? renvois? déclaratifs? sans (aucun )?contenu normatif|institutions? disparues? depuis|"
    r"sans aucun contenu normatif propre|notes? de droit transitoire)",
    re.IGNORECASE,
)

LEGACY_VEHICLES = {"DECRET_CE", "DECRET_SIMPLE"}
LEGACY_FLAGS = {"DECRET_POSSIBLE", "ABROGE"}


def _extract_prefixes(row: dict) -> set[str]:
    text = f"{row.get('articles_cles_json', '')} {row.get('title', '')} {row.get('base_legislative_json', '')}"
    return set(CHAPTER_RE.findall(text))


def audit_csv(input_csv: Path, output_csv: Path | None = None) -> dict:
    with input_csv.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))

    # 1. Inventaire indépendant des préfixes de chapitres L. actifs par code
    l_prefixes_by_code: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        if LEG_NATURE_RE.search(r.get("nature_dominante", "")):
            l_prefixes_by_code[r["code_slug"]].update(_extract_prefixes(r))

    legacy_vehicle_rows: list[str] = []
    legacy_flag_rows: list[str] = []
    contradictions: list[tuple[str, str]] = []
    autonome_dead_shells: list[str] = []
    autonome_captive_alerts: list[dict] = []
    missing_base_l: list[str] = []

    enriched_rows: list[dict] = []

    for r in rows:
        sid = r["section_id"]
        cat = r.get("categorie", "")
        act = r.get("action_recommandee", "")
        veh = r.get("vehicule_juridique", "")
        flags = set(json.loads(r.get("drapeaux_json") or "[]"))
        base_l = json.loads(r.get("base_legislative_json") or "[]")
        prefixes = _extract_prefixes(r)
        miroir_l = bool(prefixes & l_prefixes_by_code.get(r["code_slug"], set()))
        is_dead_shell = bool(DEAD_SHELL_RE.search(r.get("justification", "")))

        if veh in LEGACY_VEHICLES:
            legacy_vehicle_rows.append(sid)
        if flags & LEGACY_FLAGS:
            legacy_flag_rows.append(sid)

        if cat == "INDISPENSABLE" and act == "ABROGER":
            contradictions.append((sid, "INDISPENSABLE + ABROGER"))
        if act == "CONSERVER" and veh not in ("AUCUN", "NEGOCIATION_UE", "REVISION_CONSTITUTIONNELLE"):
            contradictions.append((sid, f"CONSERVER + vehicule={veh}"))

        if veh in ("LOI_PUIS_DECRET", "DECRET_APPLICATION_ALLEGEMENT") and not base_l:
            missing_base_l.append(sid)

        captive_alert = False
        if veh == "DECRET_AUTONOME":
            if is_dead_shell:
                autonome_dead_shells.append(sid)
            elif miroir_l or base_l:
                captive_alert = True
                autonome_captive_alerts.append({
                    "section_id": sid,
                    "code_slug": r["code_slug"],
                    "title": r.get("title", ""),
                    "action": act,
                    "shared_prefixes": sorted(prefixes & l_prefixes_by_code.get(r["code_slug"], set())),
                })

        if output_csv is not None:
            out_r = dict(r)
            out_r["audit_miroir_L_actif"] = str(miroir_l)
            out_r["audit_coquille_transitoire"] = str(is_dead_shell)
            out_r["audit_alerte_decret_captif"] = str(captive_alert)
            enriched_rows.append(out_r)

    if output_csv is not None and enriched_rows:
        output_csv.parent.mkdir(parents=True, exist_ok=True)
        with output_csv.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(enriched_rows[0].keys()))
            w.writeheader()
            w.writerows(enriched_rows)

    blocking_errors = len(legacy_vehicle_rows) + len(legacy_flag_rows) + len(contradictions)
    return {
        "total_rows": len(rows),
        "blocking_errors": blocking_errors,
        "legacy_vehicles": len(legacy_vehicle_rows),
        "legacy_flags": len(legacy_flag_rows),
        "contradictions": contradictions,
        "missing_base_l": len(missing_base_l),
        "autonome_dead_shells": len(autonome_dead_shells),
        "autonome_captive_alerts": autonome_captive_alerts,
        "ok": blocking_errors == 0 and len(autonome_captive_alerts) == 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit indépendant de cohérence juridique V3.1.")
    parser.add_argument("--input", type=Path, default=Path("data/classifications_v2.csv"))
    parser.add_argument("--output", type=Path, default=None, help="Chemin CSV enrichi (optionnel)")
    parser.add_argument("--strict", action="store_true", help="Code retour 1 si anomalie détectée")
    args = parser.parse_args(argv)

    res = audit_csv(args.input, args.output)
    print(f"Audit V3.1 sur {args.input} ({res['total_rows']:,} sections)")
    print(f"  - Anciens véhicules V3.0 (DECRET_CE/SIMPLE)      : {res['legacy_vehicles']}")
    print(f"  - Anciens drapeaux (DECRET_POSSIBLE/ABROGE)      : {res['legacy_flags']}")
    print(f"  - Contradictions internes (cat/action/véhicule)  : {len(res['contradictions'])}")
    print(f"  - Base L. manquante sur décrets d'application    : {res['missing_base_l']}")
    print(f"  - DECRET_AUTONOME sur coquilles transitoires     : {res['autonome_dead_shells']}")
    print(f"  - Alertes décrets captifs à revoir               : {len(res['autonome_captive_alerts'])}")
    for al in res["autonome_captive_alerts"][:10]:
        print(f"      ! {al['section_id']} ({al['action']}) {al['title'][:65]} | préfixes={al['shared_prefixes']}")
    if args.output:
        print(f"  -> CSV enrichi écrit : {args.output}")
    print(f"Verdict audit : {'PASS' if res['ok'] else 'WARN/FAIL'}")
    return 0 if (not args.strict or res["ok"]) else 1


if __name__ == "__main__":
    sys.exit(main())
