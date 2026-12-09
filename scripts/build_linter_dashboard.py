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
OUT_HTML = PROJECT_ROOT / "docs" / "linter.html"
OUT_SUMMARY = PROJECT_ROOT / "data" / "linter_summary.json"
OUT_CSV = PROJECT_ROOT / "data" / "linter_faults.csv"

FAMILY_LABELS = {
    "logic": "Logique & coordination (Opus 5.5)",
    "reference": "Renvois cassés & décrets zombies",
    "outdated": "Droit dépassé (institutions & francs)",
    "numbering": "Numérotation interne (doublons / sauts)",
    "wording": "Coquilles mécaniques (mots doublés / « »)",
}


def _code_label(slug: str) -> str:
    return CODES.get(slug, {}).get("titre", slug)


def build_linter_dashboard(
    *,
    linter_path: Path = LINTER_REPORT,
    drift_path: Path = DRIFT_REPORT,
    logic_path: Path = LOGIC_REPORT,
    out_html: Path = OUT_HTML,
    out_summary: Path = OUT_SUMMARY,
    out_csv: Path = OUT_CSV,
) -> dict:
    records: list[dict] = []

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
                "badge": f"logic · {b.get('stage2', {}).get('drift_type', 'DRIFT')}",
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
                    "badge": "logic · QUALIFICATION_CONFLIT",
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
                "badge": "outdated · FRANCS",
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
                "badge": f"outdated · {x['institution_key']}",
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
                "badge": f"numbering · {x['kind']}",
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
                "badge": "wording · MOT_DOUBLE",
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
                "badge": "wording · GUILLEMETS",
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
                "badge": f"reference · SUBDIVISION ABROGÉE ({x['subdiv']})",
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
                "badge": f"reference · SUBDIVISION INEXISTANTE ({x['subdiv']})",
            })

        orphan_keys: set[tuple[str, str, str]] = set()
        for x in lr.get("orphan_decrees", []):
            orphan_keys.add((x["src_art_id"], x["tgt_code"], x["tgt_norm"]))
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
                "tgt_id": "",
                "title": f"Art. {x['src_art_num']} → {x['tgt_art_num'].upper()} ({x['tgt_etat']} le {x.get('tgt_date_fin', '?')})",
                "detail": x["snippet"],
                "badge": f"reference · DÉCRET ZOMBIE ({x['tgt_etat']})",
            })

        for x in lr.get("dangling_ref_abroge", []):
            if (x["src_art_id"], x["tgt_code"], x["tgt_norm"]) in orphan_keys:
                continue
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
                "tgt_id": "",
                "title": f"Art. {x['src_art_num']} → {x['tgt_art_num'].upper()} du {_code_label(x['tgt_code'])} ({x['tgt_etat']} le {x.get('tgt_date_fin', '?')})",
                "detail": x["snippet"],
                "badge": f"reference · POINTEUR MORT ({x['tgt_etat']})",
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
    csv_fields = ["fam", "kind", "proof", "sev", "slug", "code", "src_num", "src_id", "tgt_code", "tgt_num", "tgt_id", "title", "detail"]
    with out_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(records)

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
<title>Compilateur LEGI — 5 familles de bugs objectifs du droit français</title>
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
    <h1>Compilateur LEGI — 5 familles de bugs objectifs du droit français</h1>
    <p>Généré le {today} · {codes_scanned} codes officiels ({vigueur_scanned:,} articles en vigueur) · Taxonomie 5 familles inspirée de Lexifina · 100 % vérifiable sur Légifrance</p>
  </div>
  <div style="display:flex;gap:8px;flex-wrap:wrap">
    <a class="nav-btn" href="index.html">← Explorateur Legi-Milei V3</a>
    <a class="nav-btn" href="axioms.html">⚖️ Axiomes &amp; Indétermination (V4)</a>
    <a class="nav-btn" href="proofs.html">📐 Preuves Formelles (SymPy &amp; Lean 4)</a>
  </div>
</header>
<main>
  <div class="intro">
    <b>Approche apolitique (inspirée de <code>lexifina/lean-us-law</code>) :</b> analyseur statique &amp; formel des 69 codes officiels français (snapshot LEGI DILA + Conseil constitutionnel) classant chaque anomalie en <b>5 familles</b> :
    <b><code>logic</code></b> (désynchronisations loi/décret certifiées par contre-expertise Claude Opus 5.5),
    <b><code>reference</code></b> (décrets zombies &amp; pointeurs morts vers articles abrogés/transférés),
    <b><code>outdated</code></b> (institutions officiellement supprimées &amp; montants en francs),
    <b><code>numbering</code></b> (subdivisions dupliquées ou sautées) et
    <b><code>wording</code></b> (mots doublés &amp; guillemets non fermés).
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
  <div class="filters">
    <input id="q" type="search" placeholder="Rechercher un article (ex. L. 4161-1, L. 622-19, DIRECCTE, RSI, de de)..." />
    <select id="fFam">
      <option value="">Toutes les 5 familles</option>
      <option value="logic">logic — Désynchronisations loi/décret certifiées Opus 5.5 ({by_fam.get('logic',0)})</option>
      <option value="reference">reference — Décrets zombies &amp; pointeurs morts ({by_fam.get('reference',0):,})</option>
      <option value="outdated">outdated — Institutions supprimées &amp; francs ({by_fam.get('outdated',0)})</option>
      <option value="numbering">numbering — Doublons / sauts de subdivisions ({by_fam.get('numbering',0)})</option>
      <option value="wording">wording — Mots doublés &amp; guillemets ({by_fam.get('wording',0)})</option>
    </select>
    <select id="fCode"><option value="">Tous les codes ({len(by_code)})</option></select>
    <select id="fProof">
      <option value="">Tous niveaux de preuve</option>
      <option value="certifié Opus 5.5">Certifié Opus 5.5 (contre-expertise)</option>
      <option value="prouvé statique">Prouvé statique (0 €)</option>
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
function legiUrl(id) {{ return id ? 'https://www.legifrance.gouv.fr/codes/article_lc/' + encodeURIComponent(id) : ''; }}

function renderKpis(rows) {{
  const cL = rows.filter(r => r.fam === 'logic').length;
  const cR = rows.filter(r => r.fam === 'reference').length;
  const cO = rows.filter(r => r.fam === 'outdated').length;
  const cN = rows.filter(r => r.fam === 'numbering').length;
  const cW = rows.filter(r => r.fam === 'wording').length;
  document.getElementById('kpis').innerHTML = `
    <div class="kpi"><div class="lbl">Anomalies affichées</div><div class="val">${{rows.length.toLocaleString('fr-FR')}}</div></div>
    <div class="kpi"><div class="lbl">logic (Opus 5.5)</div><div class="val" style="color:var(--purple)">${{cL}}</div></div>
    <div class="kpi"><div class="lbl">reference (renvois)</div><div class="val" style="color:var(--red)">${{cR.toLocaleString('fr-FR')}}</div></div>
    <div class="kpi"><div class="lbl">outdated (institutions/Fr)</div><div class="val" style="color:var(--teal)">${{cO}}</div></div>
    <div class="kpi"><div class="lbl">numbering (I → III)</div><div class="val" style="color:var(--blue)">${{cN}}</div></div>
    <div class="kpi"><div class="lbl">wording (coquilles)</div><div class="val" style="color:var(--amber)">${{cW}}</div></div>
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
        ${{r.src_id ? `<a href="${{legiUrl(r.src_id)}}" target="_blank" rel="noopener">↗ Voir ${{esc(r.src_num)}} sur Légifrance</a>` : ''}}
        ${{r.tgt_id ? `<a href="${{legiUrl(r.tgt_id)}}" target="_blank" rel="noopener">↗ Voir ${{esc(r.tgt_num)}} sur Légifrance</a>` : ''}}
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
    (!q || (r.title + ' ' + r.detail + ' ' + r.code + ' ' + r.src_num + ' ' + r.tgt_num + ' ' + r.tgt_code + ' ' + r.badge).toLowerCase().includes(q))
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
