#!/usr/bin/env python3
"""
Génère l'explorateur HTML interactif autonome `docs/axioms.html`
(« Étage 3 V4 — Axiomes Racines, Indétermination & Contradictions Verticales »)
ainsi que les exports ouverts `data/axioms_summary.json` et `data/axioms_findings.csv`
à partir de `db/legi_axioms_report.json`.
"""
from __future__ import annotations
import csv
from datetime import datetime
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.codes import CODES

AXIOMS_REPORT = PROJECT_ROOT / "db" / "legi_axioms_report.json"
OUT_HTML = PROJECT_ROOT / "docs" / "axioms.html"
OUT_SUMMARY = PROJECT_ROOT / "data" / "axioms_summary.json"
OUT_CSV = PROJECT_ROOT / "data" / "axioms_findings.csv"

# Codes majoritairement procéduraux / visas d'ouverture d'instance (biais de citation récurrente)
PROCEDURAL_CODES = {
    "code_justice_admin",
    "code_proc_civ",
    "code_proc_penale",
    "code_proc_civ_exec",
    "code_ceseda",
    "livre_proc_fiscales",
}


def _code_label(slug: str) -> str:
    return CODES.get(slug, {}).get("titre", slug)


def build_axioms_dashboard(
    *,
    report_path: Path = AXIOMS_REPORT,
    out_html: Path = OUT_HTML,
    out_summary: Path = OUT_SUMMARY,
    out_csv: Path = OUT_CSV,
) -> dict:
    if not report_path.exists():
        raise FileNotFoundError(f"Rapport introuvable : {report_path}. Lancez scripts/legi_axioms_analyzer.py d'abord.")

    raw = json.loads(report_path.read_text(encoding="utf-8"))
    s = raw["summary"]
    axe1 = raw["axe1"]
    axe2 = raw["axe2"]
    axe3 = raw["axe3"]

    # Enrichir les noms de codes lisibles + drapeau procédure/visa
    amb_by_code = [
        {**x, "code": _code_label(x["code_slug"])}
        for x in axe1.get("ambiguity_by_code", [])[:15]
    ]
    factories = [
        {**x, "code": _code_label(x["code_slug"]), "is_proc": x["code_slug"] in PROCEDURAL_CODES}
        for x in axe1.get("litigation_factories", [])[:200]
    ]
    bombs = [
        {**x, "code": _code_label(x["code_slug"]), "is_proc": x["code_slug"] in PROCEDURAL_CODES}
        for x in axe1.get("interpretation_bombs", [])[:150]
    ]
    root_axioms = [
        {**x, "code": _code_label(x["code_slug"])}
        for x in axe2.get("root_axioms_top", [])[:150]
    ]
    polymorphic = []
    for p in axe2.get("polymorphic_concepts", [])[:120]:
        polymorphic.append({
            **p,
            "definitions": [
                {**d, "code": _code_label(d["code_slug"])}
                for d in p["definitions"]
            ],
        })

    vertical_items: list[dict] = []
    for x in axe3.get("c3_derog_reglementaire_loi", []):
        vertical_items.append({
            "kind": "C3_DEROGATION_REGLEMENTAIRE_LOI",
            "badge": "C3 · Hiérarchie des normes (R/D → L)",
            "sev": "HAUTE",
            "axiom_ref": x["axiom_ref"],
            "code": _code_label(x["src_code"]),
            "slug": x["src_code"],
            "art_num": x["src_num"],
            "art_id": x["src_id"],
            "tgt_code": _code_label(x["tgt_code"]),
            "tgt_num": x["tgt_num"],
            "tgt_id": x["tgt_id"],
            "title": f"Art. {x['src_num']} ({_code_label(x['src_code'])}) déroge (« {x['verb']} ») à l'art. {x['tgt_num']} ({_code_label(x['tgt_code'])})",
            "detail": f"Texte réglementaire : {x['src_snippet']}\n\nArticle législatif cible (aucune habilitation réglementaire détectée) : {x['tgt_snippet']}",
            "juri_total": 0,
            "juri_constit": 0,
        })

    for x in axe3.get("c2_sanctions_automatiques", []):
        vertical_items.append({
            "kind": "C2_SANCTION_AUTOMATIQUE",
            "badge": "C2 · Sanction automatique (Art. 8 DDHC)",
            "sev": "HAUTE",
            "axiom_ref": x["axiom_ref"],
            "code": _code_label(x["code_slug"]),
            "slug": x["code_slug"],
            "art_num": x["art_num"],
            "art_id": x["art_id"],
            "tgt_code": "",
            "tgt_num": f"{x['trigger']} → {x['sanction']}",
            "tgt_id": "",
            "title": f"Art. {x['art_num']} — {x['trigger']} → {x['sanction']}",
            "detail": x["snippet"],
            "juri_total": x.get("juri_total", 0),
            "juri_constit": x.get("juri_constit", 0),
        })

    for x in axe3.get("c1_incompetence_negative", []):
        vertical_items.append({
            "kind": "C1_INCOMPETENCE_NEGATIVE",
            "badge": "C1 · Incompétence négative (Art. 34)",
            "sev": "MOYENNE",
            "axiom_ref": x["axiom_ref"],
            "code": _code_label(x["code_slug"]),
            "slug": x["code_slug"],
            "art_num": x["art_num"],
            "art_id": x["art_id"],
            "tgt_code": "",
            "tgt_num": x.get("matter", ""),
            "tgt_id": "",
            "title": f"Art. {x['art_num']} — Délégation non plafonnée au décret ({x.get('matter', '')})",
            "detail": x["snippet"],
            "juri_total": x.get("juri_total", 0),
            "juri_constit": x.get("juri_constit", 0),
        })

    for x in axe3.get("c4_erosion_axiomes_edges", []):
        vertical_items.append({
            "kind": "C4_EROSION_PRINCIPE_DIRECTEUR",
            "badge": "C4 · Érosion d'un axiome racine",
            "sev": "INFO",
            "axiom_ref": x["axiom_ref"],
            "code": _code_label(x["src_code"]),
            "slug": x["src_code"],
            "art_num": x["src_num"],
            "art_id": x["src_id"],
            "tgt_code": _code_label(x["tgt_code"]),
            "tgt_num": x["tgt_num"],
            "tgt_id": x["tgt_id"],
            "title": f"Art. {x['src_num']} déroge (« {x['verb']} ») à l'axiome racine {x['tgt_num']} ({_code_label(x['tgt_code'])})",
            "detail": x["snippet"],
            "juri_total": 0,
            "juri_constit": 0,
        })

    # Calcul du multiplicateur empirique (tranche 30-44 vs tranche 0)
    buckets = axe1.get("empirical_buckets", [])
    b0 = next((b for b in buckets if b["bucket"].startswith("0 ")), None)
    b_high = next((b for b in buckets if b["bucket"].startswith("30")), None)
    mult_litig = round(b_high["litigated_pct"] / b0["litigated_pct"], 2) if (b0 and b_high and b0["litigated_pct"] > 0) else 0.0
    mult_mean = round(b_high["mean_juri"] / b0["mean_juri"], 2) if (b0 and b_high and b0["mean_juri"] > 0) else 0.0

    summary_out = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "codes_scanned": s["codes_scanned"],
        "vigueur_articles_scanned": s["vigueur_articles_scanned"],
        "empirical_litigation_multiplier": mult_litig,
        "empirical_decisions_multiplier": mult_mean,
        "empirical_buckets": buckets,
        "axe1_litigation_factories": s["axe1_litigation_factories"],
        "axe1_interpretation_bombs": s["axe1_interpretation_bombs"],
        "axe2_root_axioms_identified": s["axe2_root_axioms_identified"],
        "axe2_legal_definitions_extracted": s["axe2_legal_definitions_extracted"],
        "axe2_polymorphic_concepts": s["axe2_polymorphic_concepts"],
        "axe3_c1_incompetence_negative": s["axe3_c1_incompetence_negative"],
        "axe3_c2_sanctions_automatiques": s["axe3_c2_sanctions_automatiques"],
        "axe3_c3_derog_reglementaire_loi": s["axe3_c3_derog_reglementaire_loi"],
        "axe3_c4_erosion_axiomes_edges": s["axe3_c4_erosion_axiomes_edges"],
        "axe3_total_vertical_tensions": len(vertical_items),
    }

    out_summary.parent.mkdir(parents=True, exist_ok=True)
    out_summary.write_text(json.dumps(summary_out, ensure_ascii=False, indent=2), encoding="utf-8")

    # Export CSV unifié (open data)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow([
            "axe", "kind", "code", "art_num", "art_id", "legifrance_url",
            "target_or_metric", "juri_total", "juri_constit", "detail",
        ])
        for x in factories:
            w.writerow([
                "axe1_indetermination", "USINE_A_CONTENTIEUX", x["code"], x["art_num"], x["art_id"],
                f"https://www.legifrance.gouv.fr/codes/article_lc/{x['art_id']}",
                f"score={x['ambiguity_score']} | {', '.join(x['fuzzy_labels'])}",
                x["juri_total"], x["juri_constit"], x["snippet"],
            ])
        for x in bombs:
            w.writerow([
                "axe1_indetermination", "BOMBE_A_INTERPRETATION", x["code"], x["art_num"], x["art_id"],
                f"https://www.legifrance.gouv.fr/codes/article_lc/{x['art_id']}",
                f"score={x['ambiguity_score']} | {', '.join(x['fuzzy_labels'])}",
                0, 0, x["snippet"],
            ])
        for x in root_axioms:
            w.writerow([
                "axe2_axiomes_racines", "AXIOME_RACINE", x["code"], x["art_num"], x["art_id"],
                f"https://www.legifrance.gouv.fr/codes/article_lc/{x['art_id']}",
                f"axiom_score={x['axiom_score']} | in={x['intra_in']}+{x['cross_in']} | out={x['out_degree']} | derog={x['derogations_count']}",
                x["juri_total"], x["juri_constit"], x["snippet"],
            ])
        for p in polymorphic:
            for d in p["definitions"]:
                w.writerow([
                    "axe2_definitions_intercodes", "CONCEPT_POLYMORPHE", d["code"], d["art_num"], d["art_id"],
                    f"https://www.legifrance.gouv.fr/codes/article_lc/{d['art_id']}",
                    f"concept={p['concept']} | nb_codes={p['nb_codes']} | div={p['avg_divergence']}",
                    0, 0, d["snippet"],
                ])
        for v in vertical_items:
            w.writerow([
                "axe3_contradictions_verticales", v["kind"], v["code"], v["art_num"], v["art_id"],
                f"https://www.legifrance.gouv.fr/codes/article_lc/{v['art_id']}",
                f"{v['tgt_code']} {v['tgt_num']}".strip(),
                v["juri_total"], v["juri_constit"], v["detail"].replace("\n", " "),
            ])

    payload = {
        "summary": summary_out,
        "amb_by_code": amb_by_code,
        "factories": factories,
        "bombs": bombs,
        "root_axioms": root_axioms,
        "polymorphic": polymorphic,
        "vertical": vertical_items,
    }
    payload_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    html_doc = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Flou juridique, axiomes &amp; contentieux réel — Audit apolitique (69 codes)</title>
<style>
  :root {{
    --bg: #0b1020; --panel: #131a30; --panel2: #192342; --border: #26335c;
    --text: #e8eefc; --muted: #9aa7c7; --accent: #60a5fa;
    --red: #f87171; --orange: #fb923c; --amber: #fbbf24; --green: #34d399; --violet: #a78bfa; --cyan: #22d3ee;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; }}
  .wrap {{ max-width: 1380px; margin: 0 auto; padding: 26px 20px 64px; }}
  .topbar {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; }}
  .nav-pills {{ display: flex; flex-wrap: wrap; gap: 8px; }}
  .nav-pill {{ color: var(--text); text-decoration: none; font-size: 13px; padding: 7px 13px; border-radius: 999px; border: 1px solid var(--border); background: var(--panel); transition: .15s; }}
  .nav-pill:hover {{ border-color: var(--accent); }}
  .nav-pill.active {{ background: rgba(167,139,250,.18); border-color: var(--violet); color: #ddd6fe; font-weight: 600; }}
  h1 {{ font-size: 27px; margin: 0 0 8px; letter-spacing: -0.02em; }}
  .subtitle {{ color: var(--muted); max-width: 1020px; margin: 0 0 22px; font-size: 14.5px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; margin-bottom: 22px; }}
  .kpi {{ background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }}
  .kpi .lbl {{ font-size: 11px; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); }}
  .kpi .val {{ font-size: 27px; font-weight: 700; margin-top: 4px; }}
  .kpi .sub {{ font-size: 12px; color: var(--muted); margin-top: 3px; }}
  .kpi.v .val {{ color: var(--violet); }}
  .kpi.r .val {{ color: var(--red); }}
  .kpi.o .val {{ color: var(--orange); }}
  .kpi.c .val {{ color: var(--cyan); }}
  .kpi.g .val {{ color: var(--green); }}
  .tabs {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 18px; border-bottom: 1px solid var(--border); padding-bottom: 12px; }}
  .tab-btn {{ background: var(--panel); color: var(--muted); border: 1px solid var(--border); border-radius: 10px; padding: 10px 16px; font-size: 14px; font-weight: 600; cursor: pointer; transition: .15s; }}
  .tab-btn:hover {{ border-color: var(--accent); color: var(--text); }}
  .tab-btn.active {{ background: rgba(96,165,250,.16); border-color: var(--accent); color: #fff; }}
  .panel-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 16px; margin-bottom: 20px; }}
  .box {{ background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; }}
  .box h3 {{ margin: 0 0 6px; font-size: 14px; color: var(--text); text-transform: uppercase; letter-spacing: .05em; }}
  .box .hint {{ font-size: 12.5px; color: var(--muted); margin: 0 0 12px; }}
  .bar-row {{ display: grid; grid-template-columns: 165px 1fr 150px; align-items: center; gap: 10px; margin: 7px 0; font-size: 12.5px; }}
  .bar-track {{ background: rgba(255,255,255,.06); border-radius: 6px; height: 11px; overflow: hidden; }}
  .bar-fill {{ height: 100%; border-radius: 6px; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 10px; margin: 14px 0 16px; align-items: center; }}
  input[type=search], select {{ background: var(--panel); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 8px 12px; font-size: 13.5px; }}
  input[type=search] {{ min-width: 280px; flex: 1; }}
  .subpills {{ display: flex; flex-wrap: wrap; gap: 8px; }}
  .subpill {{ background: var(--panel2); color: var(--muted); border: 1px solid var(--border); border-radius: 999px; padding: 6px 13px; font-size: 12.5px; cursor: pointer; }}
  .subpill.active {{ background: rgba(34,211,238,.15); border-color: var(--cyan); color: #cffafe; font-weight: 600; }}
  .cards {{ display: flex; flex-direction: column; gap: 12px; }}
  .card {{ background: var(--panel); border: 1px solid var(--border); border-left: 4px solid var(--accent); border-radius: 10px; padding: 14px 16px; }}
  .card.sev-HAUTE {{ border-left-color: var(--red); }}
  .card.sev-MOYENNE {{ border-left-color: var(--orange); }}
  .card.sev-INFO {{ border-left-color: var(--violet); }}
  .card.bomb {{ border-left-color: var(--amber); }}
  .card.axiom {{ border-left-color: var(--green); }}
  .card-head {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 7px; }}
  .badges {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }}
  .badge {{ font-size: 11px; font-weight: 700; padding: 3px 8px; border-radius: 6px; background: rgba(96,165,250,.15); color: #bfdbfe; }}
  .badge.red {{ background: rgba(248,113,113,.16); color: #fecaca; }}
  .badge.orange {{ background: rgba(251,146,60,.16); color: #fed7aa; }}
  .badge.amber {{ background: rgba(251,191,36,.16); color: #fde68a; }}
  .badge.green {{ background: rgba(52,211,153,.16); color: #a7f3d0; }}
  .badge.violet {{ background: rgba(167,139,250,.16); color: #ddd6fe; }}
  .badge.cyan {{ background: rgba(34,211,238,.14); color: #a5f3fc; }}
  .card-title {{ font-size: 15px; font-weight: 650; margin: 2px 0 6px; color: #fff; }}
  .card-detail {{ font-size: 13.5px; color: #cbd5e1; white-space: pre-line; }}
  .def-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 10px; margin-top: 10px; }}
  .def-box {{ background: var(--panel2); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; font-size: 13px; }}
  .def-box .def-head {{ font-weight: 650; color: var(--cyan); margin-bottom: 5px; display: flex; justify-content: space-between; gap: 6px; }}
  a.ext {{ color: var(--accent); text-decoration: none; font-size: 12.5px; }}
  a.ext:hover {{ text-decoration: underline; }}
  .meta-line {{ font-size: 12px; color: var(--muted); margin-top: 8px; display: flex; flex-wrap: wrap; gap: 12px; }}
  .hidden {{ display: none !important; }}
  .count-note {{ font-size: 13px; color: var(--muted); margin-bottom: 10px; }}
  footer {{ margin-top: 42px; padding-top: 16px; border-top: 1px solid var(--border); color: var(--muted); font-size: 12.5px; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div class="nav-pills">
      <a class="nav-pill" href="linter.html">🔎 Erreurs objectives (Apolitique)</a>
      <a class="nav-pill" href="proofs.html">📐 Contradictions &amp; vides (Apolitique)</a>
      <a class="nav-pill active" href="axioms.html">⚖️ Flou &amp; contentieux (Apolitique)</a>
      <a class="nav-pill" style="border-color:#ea580c;color:#fed7aa;background:rgba(124,45,18,.35)" href="index.html">✂️ Simplification libérale (Propositions)</a>
    </div>
    <div class="nav-pills">
      <a class="nav-pill" href="../data/axioms_findings.csv" download>Télécharger CSV open data</a>
      <a class="nav-pill" href="https://github.com/anonyme2704/legi-milei-V3" target="_blank">GitHub</a>
    </div>
  </div>

  <h1><span style="display:inline-block;font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:3px 10px;border-radius:999px;background:rgba(16,185,129,.18);border:1px solid #10b981;color:#a7f3d0;vertical-align:middle;margin-right:10px">Volet apolitique</span>Flou juridique, axiomes &amp; contentieux réel</h1>
  <p class="subtitle">
    Variante légère et empirique de l'« axiomatisation du Droit » appliquée aux <strong>{s['codes_scanned']} codes officiels français</strong>
    (<strong>{s['vigueur_articles_scanned']:,} articles en vigueur</strong>) croisés avec la jurisprudence réelle (CE/CAA, Cour de cassation, Conseil constitutionnel — 0 € de coût API, 100 % déterministe et vérifiable sur Légifrance).
  </p>

  <div class="kpis">
    <div class="kpi r">
      <div class="lbl">Effet prouvé du flou juridique</div>
      <div class="val">×{mult_litig:.1f}</div>
      <div class="sub">de taux de contentieux (×{mult_mean:.1f} de décisions moy.) entre articles déterminés (0) et très flous (30–44)</div>
    </div>
    <div class="kpi o">
      <div class="lbl">Axe 1 · Standards ouverts</div>
      <div class="val">{s['axe1_litigation_factories']:,} + {s['axe1_interpretation_bombs']:,}</div>
      <div class="sub">standards très sollicités (jugés) + standards dormants (0 décision)</div>
    </div>
    <div class="kpi g">
      <div class="lbl">Axe 2 · Axiomes &amp; Définitions</div>
      <div class="val">{s['axe2_root_axioms_identified']:,} · {s['axe2_polymorphic_concepts']:,}</div>
      <div class="sub">articles racines extraits par le graphe · concepts polymorphes inter-codes</div>
    </div>
    <div class="kpi v">
      <div class="lbl">Axe 3 · Tensions verticales</div>
      <div class="val">{len(vertical_items):,}</div>
      <div class="sub">C1 Incompétence nég. ({s['axe3_c1_incompetence_negative']}) · C2 Sanctions auto. ({s['axe3_c2_sanctions_automatiques']}) · C3 R→L ({s['axe3_c3_derog_reglementaire_loi']}) · C4 Érosion ({s['axe3_c4_erosion_axiomes_edges']})</div>
    </div>
  </div>

  <div class="tabs">
    <button class="tab-btn active" data-tab="axe1">Axe 1 · Indétermination × Contentieux réel</button>
    <button class="tab-btn" data-tab="axe2">Axe 2 · Axiomes Racines &amp; Définitions Inter-Codes</button>
    <button class="tab-btn" data-tab="axe3">Axe 3 · Contradictions Verticales (Axiomes → Règles)</button>
  </div>

  <!-- ================= AXE 1 ================= -->
  <section id="tab-axe1">
    <div class="panel-grid">
      <div class="box">
        <h3>Corrélation empirique : Flou rédactionnel → Procès réels</h3>
        <p class="hint">Sur les {s['vigueur_articles_scanned']:,} articles en vigueur, plus un article cumule standards ouverts, réserves et renvois, plus il génère de décisions (CE/CAA, Cass, QPC).</p>
        <div id="bucket-chart"></div>
      </div>
      <div class="box">
        <h3>Codes les plus « sous-déterminés » (% d'articles à score ≥ 35)</h3>
        <p class="hint">Part des articles combinant standards flous, exceptions empilées et pouvoir discrétionnaire (codes ≥ 30 articles).</p>
        <div id="code-amb-chart"></div>
      </div>
    </div>

    <div class="box" style="margin-bottom:14px;border-left:4px solid var(--cyan)">
      <div style="font-size:13px;color:#cbd5e1">
        <strong>Note méthodologique :</strong> un score d'indétermination élevé <strong>n'est pas un défaut en soi</strong>.
        En droit, certaines notions-cadres sont délibérément ouvertes pour laisser une marge d'appréciation au juge (ex. le référé-liberté <code>L. 521-2</code> CJA).
        De plus, les articles de procédure (CJA, CPC, CPP, CESEDA, LPF) cumulent mécaniquement des citations en tant que visas obligatoires.
        Par défaut, le filtre ci-dessous isole les <strong>règles de fond</strong> ; cliquez sur <em>Inclure procédure &amp; visas</em> pour voir l'ensemble.
      </div>
    </div>

    <div class="controls">
      <div class="subpills" id="axe1-mode">
        <button class="subpill active" data-mode="factories">Standards ouverts très sollicités (jugés)</button>
        <button class="subpill" data-mode="bombs">Standards ouverts dormants (0 décision)</button>
      </div>
      <div class="subpills" id="axe1-scope">
        <button class="subpill active" data-scope="fond">Règles de fond uniquement</button>
        <button class="subpill" data-scope="all">Inclure procédure &amp; visas (CJA, CPC, CESEDA…)</button>
      </div>
      <input type="search" id="axe1-search" placeholder="Filtrer par code, article, standard flou (ex: intérêt public majeur, CGI, bonne foi…)">
    </div>
    <div class="count-note" id="axe1-count"></div>
    <div class="cards" id="axe1-list"></div>
  </section>

  <!-- ================= AXE 2 ================= -->
  <section id="tab-axe2" class="hidden">
    <div class="controls">
      <div class="subpills" id="axe2-mode">
        <button class="subpill active" data-mode="axioms">Axiomes racines extraits par le graphe LEGI</button>
        <button class="subpill" data-mode="poly">Définitions polymorphes inter-codes</button>
      </div>
      <input type="search" id="axe2-search" placeholder="Rechercher un concept (producteur, navire, courtier…) ou un axiome racine (L. 233-3, 226-13…)">
    </div>
    <div class="count-note" id="axe2-count"></div>
    <div class="cards" id="axe2-list"></div>
  </section>

  <!-- ================= AXE 3 ================= -->
  <section id="tab-axe3" class="hidden">
    <div class="controls">
      <div class="subpills" id="axe3-filter">
        <button class="subpill active" data-kind="ALL">Toutes les tensions ({len(vertical_items)})</button>
        <button class="subpill" data-kind="C3_DEROGATION_REGLEMENTAIRE_LOI">C3 · Dérogation R/D → L ({s['axe3_c3_derog_reglementaire_loi']})</button>
        <button class="subpill" data-kind="C2_SANCTION_AUTOMATIQUE">C2 · Sanctions automatiques Art. 8 ({s['axe3_c2_sanctions_automatiques']})</button>
        <button class="subpill" data-kind="C1_INCOMPETENCE_NEGATIVE">C1 · Incompétence négative Art. 34 ({s['axe3_c1_incompetence_negative']})</button>
        <button class="subpill" data-kind="C4_EROSION_PRINCIPE_DIRECTEUR">C4 · Érosion des axiomes ({s['axe3_c4_erosion_axiomes_edges']})</button>
      </div>
      <input type="search" id="axe3-search" placeholder="Filtrer par code, article, matière (budget carbone, inéligibilité, secret médical…)">
    </div>
    <div class="count-note" id="axe3-count"></div>
    <div class="cards" id="axe3-list"></div>
  </section>

  <footer>
    Généré le {summary_out['updated_at']} · Sources officielles DILA Open Data (LEGI, CONSTIT, CASS) &amp; Justice administrative (CE/CAA) ·
    Code reproductible : <code>scripts/legi_axioms_analyzer.py</code> &amp; <code>scripts/build_axioms_dashboard.py</code>.
    Les tensions verticales (C1–C4) constituent des signaux structurels objectifs à soumettre à l'analyse juridique ou au contrôle QPC, pas des annulations automatiques.
  </footer>
</div>

<script>
const DATA = {payload_json};

const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}}[c]));
const legiUrl = id => id ? `https://www.legifrance.gouv.fr/codes/article_lc/${{encodeURIComponent(id)}}` : "#";

// --- Navigation entre les 3 axes ---
document.querySelectorAll(".tab-btn").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    const t = btn.dataset.tab;
    ["axe1","axe2","axe3"].forEach(id => document.getElementById("tab-" + id).classList.toggle("hidden", id !== t));
  }});
}});

// --- Graphiques Axe 1 ---
function renderCharts() {{
  const buckets = DATA.summary.empirical_buckets || [];
  const maxPct = Math.max(1, ...buckets.map(b => b.litigated_pct));
  document.getElementById("bucket-chart").innerHTML = buckets.map(b => {{
    const w = Math.max(2, (b.litigated_pct / maxPct) * 100);
    const col = b.litigated_pct >= 17 ? "var(--red)" : b.litigated_pct >= 11 ? "var(--orange)" : "var(--accent)";
    return `<div class="bar-row">
      <div><strong>${{esc(b.bucket)}}</strong><br><span style="color:var(--muted);font-size:11px">${{b.articles.toLocaleString("fr-FR")}} art.</span></div>
      <div class="bar-track"><div class="bar-fill" style="width:${{w.toFixed(1)}}%;background:${{col}}"></div></div>
      <div style="text-align:right"><strong>${{b.litigated_pct.toFixed(1)}} %</strong> jugés<br><span style="color:var(--muted);font-size:11px">moy. ${{b.mean_juri.toFixed(2)}} déc.</span></div>
    </div>`;
  }}).join("");

  const codes = (DATA.amb_by_code || []).slice(0, 10);
  const maxC = Math.max(0.1, ...codes.map(c => c.high_amb_pct));
  document.getElementById("code-amb-chart").innerHTML = codes.map(c => {{
    const w = Math.max(2, (c.high_amb_pct / maxC) * 100);
    return `<div class="bar-row">
      <div style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="${{esc(c.code)}}">${{esc(c.code)}}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${{w.toFixed(1)}}%;background:var(--violet)"></div></div>
      <div style="text-align:right"><strong>${{c.high_amb_pct.toFixed(2)}} %</strong> (${{c.high_amb_count}} art.)</div>
    </div>`;
  }}).join("");
}}

// --- Rendu Axe 1 ---
let axe1Mode = "factories";
let axe1Scope = "fond";
function renderAxe1() {{
  const q = document.getElementById("axe1-search").value.trim().toLowerCase();
  const src = axe1Mode === "factories" ? DATA.factories : DATA.bombs;
  const rows = src.filter(x =>
    (axe1Scope === "all" || !x.is_proc) &&
    (!q || (x.code + " " + x.art_num + " " + x.fuzzy_labels.join(" ") + " " + x.snippet).toLowerCase().includes(q))
  );
  const scopeLbl = axe1Scope === "fond" ? "règles de fond uniquement" : "fond + procédure/visas";
  document.getElementById("axe1-count").textContent = `${{rows.length}} article(s) affiché(s) (${{scopeLbl}})`;
  document.getElementById("axe1-list").innerHTML = rows.slice(0, 80).map(x => {{
    const isBomb = axe1Mode === "bombs";
    const badges = (x.fuzzy_labels || []).map(f => `<span class="badge amber">${{esc(f)}}</span>`).join("");
    const procBadge = x.is_proc ? `<span class="badge violet">Procédure / visa</span>` : "";
    const juri = isBomb
      ? `<span class="badge violet">0 décision recensée (dormant)</span>`
      : `<span class="badge red">${{x.juri_total.toLocaleString("fr-FR")}} décisions (Admin ${{x.juri_admin}} · Cass ${{x.juri_cass}} · QPC ${{x.juri_constit}})</span>`;
    return `<div class="card ${{isBomb ? "bomb" : "sev-HAUTE"}}">
      <div class="card-head">
        <div class="badges">
          <span class="badge">Score ouverture ${{x.ambiguity_score}}/100</span>
          ${{procBadge}}
          ${{juri}}
          ${{badges}}
        </div>
        <a class="ext" href="${{legiUrl(x.art_id)}}" target="_blank">Voir sur Légifrance ↗</a>
      </div>
      <div class="card-title">${{esc(x.code)}} — Art. ${{esc(x.art_num)}}</div>
      <div class="card-detail">${{esc(x.snippet)}}…</div>
      <div class="meta-line">
        <span>Exceptions/réserves : <strong>${{x.exc_occ}}</strong></span>
        <span>Pouvoir discrétionnaire : <strong>${{x.disc_occ}}</strong></span>
        <span>Renvois sortants : <strong>${{x.out_refs}}</strong></span>
        ${{x.date_debut ? `<span>Version du ${{esc(x.date_debut)}}</span>` : ""}}
      </div>
    </div>`;
  }}).join("");
}}

document.querySelectorAll("#axe1-mode .subpill").forEach(p => {{
  p.addEventListener("click", () => {{
    document.querySelectorAll("#axe1-mode .subpill").forEach(b => b.classList.remove("active"));
    p.classList.add("active");
    axe1Mode = p.dataset.mode;
    renderAxe1();
  }});
}});
document.querySelectorAll("#axe1-scope .subpill").forEach(p => {{
  p.addEventListener("click", () => {{
    document.querySelectorAll("#axe1-scope .subpill").forEach(b => b.classList.remove("active"));
    p.classList.add("active");
    axe1Scope = p.dataset.scope;
    renderAxe1();
  }});
}});
document.getElementById("axe1-search").addEventListener("input", renderAxe1);

// --- Rendu Axe 2 ---
let axe2Mode = "axioms";
function renderAxe2() {{
  const q = document.getElementById("axe2-search").value.trim().toLowerCase();
  if (axe2Mode === "axioms") {{
    const rows = DATA.root_axioms.filter(x => !q || (x.code + " " + x.art_num + " " + x.section_path + " " + x.snippet).toLowerCase().includes(q));
    document.getElementById("axe2-count").textContent = `${{rows.length}} axiome(s) racine(s) affiché(s) (classés par centralité de graphe & indépendance)`;
    document.getElementById("axe2-list").innerHTML = rows.slice(0, 80).map((x, i) => `
      <div class="card axiom">
        <div class="card-head">
          <div class="badges">
            <span class="badge green">#${{i + 1}} · Score axiome ${{x.axiom_score}}</span>
            <span class="badge cyan">${{x.in_total}} citations entrantes (intra ${{x.intra_in}} · inter-codes ${{x.cross_in}})</span>
            <span class="badge">Renvois sortants : ${{x.out_degree}}</span>
            ${{x.derogations_count > 0 ? `<span class="badge orange">${{x.derogations_count}} dérogation(s) explicite(s)</span>` : ""}}
          </div>
          <a class="ext" href="${{legiUrl(x.art_id)}}" target="_blank">Légifrance ↗</a>
        </div>
        <div class="card-title">${{esc(x.code)}} — Art. ${{esc(x.art_num)}}</div>
        <div class="card-detail">${{esc(x.snippet)}}…</div>
        <div class="meta-line">
          <span>Jurisprudence : <strong>${{x.juri_total}}</strong> déc. (dont ${{x.juri_constit}} QPC/DC)</span>
          ${{x.section_path ? `<span>${{esc(x.section_path)}}</span>` : ""}}
        </div>
      </div>`).join("");
  }} else {{
    const rows = DATA.polymorphic.filter(p => !q || (p.concept + " " + p.definitions.map(d => d.code + " " + d.art_num + " " + d.snippet).join(" ")).toLowerCase().includes(q));
    document.getElementById("axe2-count").textContent = `${{rows.length}} concept(s) défini(s) différemment dans plusieurs codes`;
    document.getElementById("axe2-list").innerHTML = rows.map(p => `
      <div class="card sev-MOYENNE">
        <div class="card-head">
          <div class="badges">
            <span class="badge orange">Concept polymorphe</span>
            <span class="badge cyan">${{p.nb_codes}} codes</span>
            <span class="badge violet">Divergence lexicale : ${{(p.avg_divergence * 100).toFixed(0)}} %</span>
          </div>
        </div>
        <div class="card-title">« ${{esc(p.concept)}} »</div>
        <div class="def-grid">
          ${{p.definitions.map(d => `
            <div class="def-box">
              <div class="def-head">
                <span>${{esc(d.code)}} — Art. ${{esc(d.art_num)}}</span>
                <a class="ext" href="${{legiUrl(d.art_id)}}" target="_blank">↗</a>
              </div>
              <div>${{esc(d.snippet)}}</div>
            </div>`).join("")}}
        </div>
      </div>`).join("");
  }}
}}

document.querySelectorAll("#axe2-mode .subpill").forEach(p => {{
  p.addEventListener("click", () => {{
    document.querySelectorAll("#axe2-mode .subpill").forEach(b => b.classList.remove("active"));
    p.classList.add("active");
    axe2Mode = p.dataset.mode;
    renderAxe2();
  }});
}});
document.getElementById("axe2-search").addEventListener("input", renderAxe2);

// --- Rendu Axe 3 ---
let axe3Kind = "ALL";
function renderAxe3() {{
  const q = document.getElementById("axe3-search").value.trim().toLowerCase();
  const rows = DATA.vertical.filter(v =>
    (axe3Kind === "ALL" || v.kind === axe3Kind) &&
    (!q || (v.code + " " + v.art_num + " " + v.title + " " + v.detail + " " + v.tgt_code).toLowerCase().includes(q))
  );
  document.getElementById("axe3-count").textContent = `${{rows.length}} tension(s) verticale(s) affichée(s)`;
  document.getElementById("axe3-list").innerHTML = rows.map(v => {{
    const bClass = v.sev === "HAUTE" ? "red" : v.sev === "MOYENNE" ? "orange" : "violet";
    return `<div class="card sev-${{v.sev}}">
      <div class="card-head">
        <div class="badges">
          <span class="badge ${{bClass}}">${{esc(v.badge)}}</span>
          ${{v.juri_constit > 0 ? `<span class="badge red">Déjà ${{v.juri_constit}} QPC/DC</span>` : ""}}
          ${{v.juri_total > 0 ? `<span class="badge cyan">${{v.juri_total}} déc.</span>` : ""}}
        </div>
        <div>
          <a class="ext" href="${{legiUrl(v.art_id)}}" target="_blank">Article source ↗</a>
          ${{v.tgt_id ? ` · <a class="ext" href="${{legiUrl(v.tgt_id)}}" target="_blank">Article cible ↗</a>` : ""}}
        </div>
      </div>
      <div class="card-title">${{esc(v.code)}} — ${{esc(v.title)}}</div>
      <div class="card-detail">${{esc(v.detail)}}</div>
      <div class="meta-line"><span>Axiome de référence : <strong>${{esc(v.axiom_ref)}}</strong></span></div>
    </div>`;
  }}).join("");
}}

document.querySelectorAll("#axe3-filter .subpill").forEach(p => {{
  p.addEventListener("click", () => {{
    document.querySelectorAll("#axe3-filter .subpill").forEach(b => b.classList.remove("active"));
    p.classList.add("active");
    axe3Kind = p.dataset.kind;
    renderAxe3();
  }});
}});
document.getElementById("axe3-search").addEventListener("input", renderAxe3);

renderCharts();
renderAxe1();
renderAxe2();
renderAxe3();
</script>
</body>
</html>
"""
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html_doc, encoding="utf-8")
    print(
        f"Explorateur Axiomes & Indétermination V4 généré : {out_html} ({out_html.stat().st_size // 1024} Ko) "
        f"+ {out_csv.name} | Axe1={s['axe1_litigation_factories']}+{s['axe1_interpretation_bombs']} "
        f"| Axe2={s['axe2_root_axioms_identified']}/{s['axe2_polymorphic_concepts']} "
        f"| Axe3={len(vertical_items)}"
    )
    return summary_out


def main() -> int:
    build_axioms_dashboard()
    return 0


if __name__ == "__main__":
    sys.exit(main())
