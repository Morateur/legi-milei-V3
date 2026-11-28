#!/usr/bin/env python3
"""
Synthèse croisée (Centralité LEGI × Jurisprudence × Classification LLM) en bout de chaîne.

Produit :
1. Les 4 quadrants normalisés par rang percentile intra-code (neutralise l'effet d'échelle).
2. Les drapeaux d'alerte sur les sections classées A_SUPPRIMER (QPC/DC, Noyau dur, Pivot silencieux).
3. Le sous-classement des pivots techniques silencieux (compteur Lifou / outre-mer, annexes, forte centralité).
4. Un CSV enrichi et un rapport Markdown prêt pour la relecture manuelle.
"""

from __future__ import annotations

import argparse
import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

OUTRE_MER_RE = re.compile(
    r"\b(?:outre[- ]mer|polyn[ée]sie|nouvelle[- ]cal[ée]donie|wallis|futuna|"
    r"terres\s+australes|taaf|saint[- ]barth[ée]lemy|saint[- ]martin|saint[- ]pierre|"
    r"sp[ée]cialit[ée]\s+l[ée]gislative|table\s+d['’]applicabilit[ée]|compteur\s+lifou)\b",
    re.IGNORECASE,
)

ANNEXE_RE = re.compile(
    r"\b(?:annexe(?:\s+pr[ée]liminaire)?|table\s+des\s+mati[èe]res|grille\s+de\s+correspondance)\b",
    re.IGNORECASE,
)


def _to_float(val: str | None) -> float:
    if val is None or val == "":
        return 0.0
    try:
        return float(val)
    except ValueError:
        return 0.0


def _to_int(val: str | None) -> int:
    return int(round(_to_float(val)))


def compute_intra_code_percentiles(rows: list[dict[str, str]], col: str) -> list[float]:
    """Calcule le rang percentile intra-code (équivalent pandas groupby().rank(pct=True))."""
    by_code: dict[str, list[tuple[int, float]]] = defaultdict(list)
    for idx, row in enumerate(rows):
        by_code[row.get("code_slug", "")].append((idx, _to_float(row.get(col))))

    pcts = [0.0] * len(rows)
    for items in by_code.values():
        n = len(items)
        if n == 0:
            continue
        sorted_items = sorted(items, key=lambda x: x[1])
        i = 0
        while i < n:
            j = i
            val = sorted_items[i][1]
            while j < n and sorted_items[j][1] == val:
                j += 1
            # Rang moyen (base 1) divisé par n
            avg_rank = ((i + 1) + j) / 2.0
            pct = avg_rank / n
            for k in range(i, j):
                pcts[sorted_items[k][0]] = round(pct, 4)
            i = j
    return pcts


def assign_quadrant(
    cent_total: int,
    cent_pct: float,
    juri_total: int,
    juri_pct: float,
    juri_constit: int,
    threshold: float,
) -> str:
    high_c = (cent_total > 0) and (cent_pct >= threshold)
    high_j = ((juri_total > 0) and (juri_pct >= threshold)) or (juri_constit > 0)
    if high_c and high_j:
        return "1. Noyau dur vivant"
    if not high_c and high_j:
        return "2. Norme pathogène / irritante"
    if high_c and not high_j:
        return "3. Pivot technique silencieux"
    return "4. Droit mort (candidat abrogation)"


def classify_silent_pivot(row: dict[str, str], cent_total: int, pivot_cit_threshold: int) -> str:
    """Sous-classe un pivot technique silencieux pour distinguer les faux positifs structurels."""
    blob = " ".join(
        row.get(k, "") or ""
        for k in ("title", "articles_cles_json", "justification")
    )
    if OUTRE_MER_RE.search(blob):
        return "TABLE_APPLICABILITE_OM"
    if ANNEXE_RE.search(row.get("title", "") or "") or ANNEXE_RE.search(row.get("articles_cles_json", "") or ""):
        return "ANNEXE_TECHNIQUE"
    if cent_total >= pivot_cit_threshold:
        return "PIVOT_FORTE_CENTRALITE"
    return "PIVOT_STANDARD"


def build_alerts(
    categorie: str,
    quadrant: str,
    juri_constit: int,
    pivot_subtype: str,
) -> str:
    if categorie != "A_SUPPRIMER":
        return ""
    flags: list[str] = []
    if juri_constit > 0:
        flags.append("ALERTE_QPC")
    if quadrant.startswith("1."):
        flags.append("NOYAU_DUR_A_SUPPRIMER")
    elif quadrant.startswith("3."):
        flags.append("PIVOT_TECHNIQUE_SILENCIEUX")
        if pivot_subtype in ("TABLE_APPLICABILITE_OM", "ANNEXE_TECHNIQUE", "PIVOT_FORTE_CENTRALITE"):
            flags.append(pivot_subtype)
    return "|".join(flags)


def render_markdown_report(
    rows: list[dict[str, str]],
    threshold: float,
    pivot_cit_threshold: int,
) -> str:
    quadrants = [
        "1. Noyau dur vivant",
        "2. Norme pathogène / irritante",
        "3. Pivot technique silencieux",
        "4. Droit mort (candidat abrogation)",
    ]
    cats = ["A_SUPPRIMER", "FACULTATIF", "INDISPENSABLE"]

    counts: dict[tuple[str, str], int] = Counter(
        (r["quadrant"], r.get("categorie", "")) for r in rows
    )

    lines: list[str] = [
        "# Audit 4 quadrants — Centralité LEGI × Jurisprudence",
        "",
        f"- **Sections analysées :** {len(rows)}",
        f"- **Seuil percentile intra-code :** top {int(round((1 - threshold) * 100))} % (`>= {threshold:.2f}`)",
        f"- **Seuil forte centralité (pivots silencieux) :** `>= {pivot_cit_threshold}` citations externes",
        "",
        "## 1. Matrice 4 quadrants (normalisée par code)",
        "",
        "| Quadrant | A_SUPPRIMER | FACULTATIF | INDISPENSABLE | Total |",
        "|---|---:|---:|---:|---:|",
    ]

    col_totals = Counter()
    for q in quadrants:
        vals = [counts[(q, c)] for c in cats]
        for c, v in zip(cats, vals):
            col_totals[c] += v
        lines.append(f"| {q} | {vals[0]} | {vals[1]} | {vals[2]} | {sum(vals)} |")
    lines.append(
        f"| **Total** | **{col_totals['A_SUPPRIMER']}** | **{col_totals['FACULTATIF']}** | "
        f"**{col_totals['INDISPENSABLE']}** | **{len(rows)}** |"
    )

    # Sous-classement des pivots silencieux A_SUPPRIMER
    pivots_sup = [
        r for r in rows
        if r.get("categorie") == "A_SUPPRIMER" and r["quadrant"].startswith("3.")
    ]
    sub_counts = Counter(r["pivot_subtype"] for r in pivots_sup)
    lines.extend([
        "",
        f"## 2. Sous-classement des pivots techniques silencieux `A_SUPPRIMER` (n = {len(pivots_sup)})",
        "",
        "| Sous-type | Nb sections | Interprétation |",
        "|---|---:|---|",
        f"| `TABLE_APPLICABILITE_OM` | {sub_counts['TABLE_APPLICABILITE_OM']} | Faux positif probable (compteur Lifou / outre-mer) |",
        f"| `ANNEXE_TECHNIQUE` | {sub_counts['ANNEXE_TECHNIQUE']} | Faux positif probable (ancre normative / annexe) |",
        f"| `PIVOT_FORTE_CENTRALITE` | {sub_counts['PIVOT_FORTE_CENTRALITE']} | Revue prioritaire (`>= {pivot_cit_threshold}` citations externes) |",
        f"| `PIVOT_STANDARD` | {sub_counts['PIVOT_STANDARD']} | Vérifier les renvois avant abrogation |",
    ])

    # Top 15 alertes QPC sur A_SUPPRIMER
    qpc_alerts = sorted(
        [r for r in rows if r.get("categorie") == "A_SUPPRIMER" and _to_int(r.get("juri_constit_count")) > 0],
        key=lambda r: (_to_int(r.get("juri_constit_count")), _to_int(r.get("citations_externes_total"))),
        reverse=True,
    )
    lines.extend([
        "",
        f"## 3. Alertes Conseil constitutionnel (DC/QPC) sur `A_SUPPRIMER` (n = {len(qpc_alerts)}, Top 15)",
        "",
        "| Code | Section | Titre | DC/QPC | Juri tot. | Cit. ext. |",
        "|---|---|---|---:|---:|---:|",
    ])
    for r in qpc_alerts[:15]:
        title = (r.get("title") or "").replace("|", "/").strip()[:75]
        lines.append(
            f"| `{r.get('code_slug')}` | `{r.get('section_id')}` | {title} | "
            f"{_to_int(r.get('juri_constit_count'))} | {_to_int(r.get('juri_decisions_total'))} | "
            f"{_to_int(r.get('citations_externes_total'))} |"
        )

    # Top 15 pivots silencieux A_SUPPRIMER
    pivots_top = sorted(
        pivots_sup,
        key=lambda r: (_to_int(r.get("citations_externes_total")), _to_int(r.get("citations_externes_max"))),
        reverse=True,
    )
    lines.extend([
        "",
        f"## 4. Top 15 pivots techniques silencieux `A_SUPPRIMER`",
        "",
        "| Code | Section | Sous-type | Titre | Cit. ext. | Juri tot. |",
        "|---|---|---|---|---:|---:|",
    ])
    for r in pivots_top[:15]:
        title = (r.get("title") or "").replace("|", "/").strip()[:70]
        lines.append(
            f"| `{r.get('code_slug')}` | `{r.get('section_id')}` | `{r['pivot_subtype']}` | "
            f"{title} | {_to_int(r.get('citations_externes_total'))} | {_to_int(r.get('juri_decisions_total'))} |"
        )

    lines.append("")
    return "\n".join(lines)


def run_audit(
    input_csv: Path,
    out_csv: Path,
    out_md: Path,
    threshold: float = 0.70,
    pivot_cit_threshold: int = 15,
) -> None:
    with input_csv.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    cent_pcts = compute_intra_code_percentiles(rows, "citations_externes_total")
    juri_pcts = compute_intra_code_percentiles(rows, "juri_decisions_total")

    extra_cols = ["cent_pct", "jur_pct", "quadrant", "pivot_subtype", "alertes_audit"]
    out_fields = fieldnames + [c for c in extra_cols if c not in fieldnames]

    for idx, row in enumerate(rows):
        cent_total = _to_int(row.get("citations_externes_total"))
        juri_total = _to_int(row.get("juri_decisions_total"))
        juri_constit = _to_int(row.get("juri_constit_count"))

        quadrant = assign_quadrant(
            cent_total, cent_pcts[idx], juri_total, juri_pcts[idx], juri_constit, threshold
        )
        pivot_subtype = (
            classify_silent_pivot(row, cent_total, pivot_cit_threshold)
            if quadrant.startswith("3.")
            else ""
        )
        alertes = build_alerts(row.get("categorie", ""), quadrant, juri_constit, pivot_subtype)

        row["cent_pct"] = f"{cent_pcts[idx]:.4f}"
        row["jur_pct"] = f"{juri_pcts[idx]:.4f}"
        row["quadrant"] = quadrant
        row["pivot_subtype"] = pivot_subtype
        row["alertes_audit"] = alertes

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=out_fields)
        writer.writeheader()
        writer.writerows(rows)

    report = render_markdown_report(rows, threshold, pivot_cit_threshold)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(report, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Audit croisé 4 quadrants (Centralité LEGI × Jurisprudence) et sous-classement des pivots silencieux."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("data/classifications_v2.csv"),
        help="CSV enrichi en entrée (défaut: data/classifications_v2.csv)",
    )
    parser.add_argument(
        "--out-csv",
        type=Path,
        default=Path("data/audit_quadrants.csv"),
        help="CSV enrichi en sortie (défaut: data/audit_quadrants.csv)",
    )
    parser.add_argument(
        "--out-md",
        type=Path,
        default=Path("data/audit_quadrants_report.md"),
        help="Rapport Markdown de synthèse (défaut: data/audit_quadrants_report.md)",
    )
    parser.add_argument(
        "--percentile-threshold",
        type=float,
        default=0.70,
        help="Seuil de rang percentile intra-code pour les axes hauts (défaut: 0.70)",
    )
    parser.add_argument(
        "--pivot-cit-threshold",
        type=int,
        default=15,
        help="Seuil de citations externes pour l'alerte PIVOT_FORTE_CENTRALITE (défaut: 15)",
    )
    args = parser.parse_args()

    run_audit(
        input_csv=args.input,
        out_csv=args.out_csv,
        out_md=args.out_md,
        threshold=args.percentile_threshold,
        pivot_cit_threshold=args.pivot_cit_threshold,
    )
    print(f"✅ CSV généré : {args.out_csv}")
    print(f"✅ Rapport généré : {args.out_md}")


if __name__ == "__main__":
    main()
