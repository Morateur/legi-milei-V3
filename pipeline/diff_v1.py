"""
Comparaison v1 (Mistral Small 4) vs v2 (Claude / Gemini) sur les mêmes section_id :
- Matrice de confusion
- Taux d'accord global et par code
- Amélioration de la calibration de confiance
- Élimination du drapeau ABROGE halluciné
- Principaux renversements (flips INDISPENSABLE <-> A_SUPPRIMER)
"""
from __future__ import annotations
from collections import Counter, defaultdict
import csv
from pathlib import Path

from . import db
from .config import DB_PATH, V1_BASELINE_DIR


def load_v1_records(v1_csv: Path | None = None) -> dict[str, dict]:
    path = v1_csv or (V1_BASELINE_DIR / "classifications.csv")
    if not path.exists():
        return {}
    out: dict[str, dict] = {}
    with path.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            out[r["section_id"]] = r
    return out


def compare_v1_vs_v2(
    *,
    code_slug: str | None = None,
    db_path: Path = DB_PATH,
    v1_csv: Path | None = None,
) -> dict:
    v1 = load_v1_records(v1_csv)
    v2_rows = db.effective_classifications(code_slug=code_slug, db_path=db_path)

    matched = 0
    agreements = 0
    confusion: dict[str, Counter] = defaultdict(Counter)
    v1_low_conf = 0
    v2_low_conf = 0
    v1_abroge_halluc = 0
    major_flips: list[dict] = []

    for r2 in v2_rows:
        sid = r2["section_id"]
        if sid not in v1:
            continue
        r1 = v1[sid]
        matched += 1
        c1 = r1["categorie"]
        c2 = r2["categorie"]
        confusion[c1][c2] += 1
        if c1 == c2:
            agreements += 1

        try:
            if int(r1["confiance"]) <= 30:
                v1_low_conf += 1
        except Exception:
            pass
        if (r2["confiance"] or 0) <= 30:
            v2_low_conf += 1
        if "ABROGE" in (r1.get("drapeaux") or ""):
            v1_abroge_halluc += 1

        if (c1 == "A_SUPPRIMER" and c2 == "INDISPENSABLE") or (
            c1 == "INDISPENSABLE" and c2 == "A_SUPPRIMER"
        ):
            major_flips.append({
                "section_id": sid,
                "code_slug": r2["code_slug"],
                "title": r2["title"],
                "v1_cat": c1,
                "v1_conf": r1["confiance"],
                "v2_cat": c2,
                "v2_conf": r2["confiance"],
                "v2_vehicle": r2["vehicule_juridique"],
                "v2_justification": r2["justification"],
            })

    return {
        "matched_sections": matched,
        "agreement_count": agreements,
        "agreement_pct": (agreements * 100.0 / matched) if matched else 0.0,
        "confusion": {k: dict(v) for k, v in confusion.items()},
        "v1_low_conf_count": v1_low_conf,
        "v2_low_conf_count": v2_low_conf,
        "v1_abroge_hallucinations": v1_abroge_halluc,
        "major_flips": major_flips[:50],
    }
