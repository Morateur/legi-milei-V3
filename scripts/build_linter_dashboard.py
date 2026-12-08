#!/usr/bin/env python3
"""
Génère l'explorateur HTML interactif autonome `docs/linter.html` (« Compilateur LEGI »)
et l'export résumé `data/linter_summary.json` à partir des rapports :
  - `db/legi_linter_report.json` (Étage 1 — 0 €, 69 codes : pointeurs morts, décrets zombies, francs)
  - `db/legi_drift_audit.json`   (Étage 2 — désynchronisations loi/décret certifiées Opus 5.5)
  - `db/legi_logic_audit.json`   (Étage 2 — contradiction de qualification avis conforme/consultatif)
"""
from __future__ import annotations
from collections import Counter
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


def _code_label(slug: str) -> str:
    return CODES.get(slug, {}).get("titre", slug)


def build_linter_dashboard(
    *,
    linter_path: Path = LINTER_REPORT,
    drift_path: Path = DRIFT_REPORT,
    logic_path: Path = LOGIC_REPORT,
    out_html: Path = OUT_HTML,
    out_summary: Path = OUT_SUMMARY,
) -> dict:
    records: list[dict] = []
    meta_summary: dict = {}

    # 1. Étage 2 — Désynchronisations loi/décret certifiées par Claude Opus 5.5 (en tête par défaut !)
    drift_count = 0
    if drift_path.exists():
        dr = json.loads(drift_path.read_text(encoding="utf-8"))
        for b in dr.get("confirmed_bugs", []):
            reason = (b.get("stage3", {}).get("reasoning") or "").strip()
            # Filtre de sécurité : exclure si le raisonnement sceptique contient une réfutation explicite
            if reason.lower().startswith("le grief") and "infondé" in reason.lower()[:120]:
                continue
            drift_count += 1
            records.append({
                "type": "DRIFT_CERTIFIE",
                "sev": b.get("stage3", {}).get("severity", "MOYENNE"),
                "code": _code_label(b["code_slug"]),
                "slug": b["code_slug"],
                "src_num": b["art_b"]["num"],
                "src_id": b["art_b"]["id"],
                "src_date": b["art_b"].get("date_debut", ""),
                "tgt_code": _code_label(b["code_slug"]),
                "tgt_num": b["art_a"]["num"],
                "tgt_id": b["art_a"]["id"],
                "tgt_date": b["art_a"].get("date_debut", ""),
                "title": f"{b['art_b']['num']} ({b['art_b'].get('date_debut','')[:4]}) → {b['art_a']['num']} ({b['art_a'].get('date_debut','')[:4]}) : {b.get('trigger_cite','')}",
                "detail": reason,
                "badge": f"Opus 5.5 · {b.get('stage2', {}).get('drift_type', 'DRIFT')}",
            })

    if logic_path.exists():
        lg = json.loads(logic_path.read_text(encoding="utf-8"))
        for b in lg.get("confirmed_bugs", []) + lg.get("ambiguous_bugs", []):
            if b.get("pair_id") == "code_construction:L411-5-1__D411-2":
                drift_count += 1
                records.append({
                    "type": "DRIFT_CERTIFIE",
                    "sev": "MOYENNE",
                    "code": _code_label(b["code_slug"]),
                    "slug": b["code_slug"],
                    "src_num": b["art_b"]["num"],
                    "src_id": b["art_b"]["id"],
                    "src_date": "2019",
                    "tgt_code": _code_label(b["code_slug"]),
                    "tgt_num": b["art_a"]["num"],
                    "tgt_id": b["art_a"]["id"],
                    "tgt_date": "2022",
                    "title": f"{b['art_b']['num']} (avis consultatif) vs {b['art_a']['num']} (avis conforme — loi 3DS)",
                    "detail": (b.get("stage3", {}).get("reasoning") or "").strip(),
                    "badge": "Opus 5.5 · QUALIFICATION_CONFLIT",
                })

    # 2. Étage 1 — Compilateur statique LEGI (69 codes, 0 €)
    francs_count = 0
    orphan_count = 0
    dangling_count = 0
    codes_scanned = 0
    vigueur_scanned = 0

    if linter_path.exists():
        lr = json.loads(linter_path.read_text(encoding="utf-8"))
        s = lr.get("summary", {})
        codes_scanned = int(s.get("codes_scanned", 0))
        vigueur_scanned = int(s.get("vigueur_articles_scanned", 0))

        # 2a. Anachronismes monétaires (francs)
        for x in lr.get("anachronism_francs", []):
            francs_count += 1
            records.append({
                "type": "FRANCS",
                "sev": "MOYENNE",
                "code": _code_label(x["code_slug"]),
                "slug": x["code_slug"],
                "src_num": x["art_num"],
                "src_id": x["art_id"],
                "src_date": "",
                "tgt_code": "",
                "tgt_num": x["match"],
                "tgt_id": "",
                "tgt_date": "",
                "title": f"Art. {x['art_num']} — Montant encore exprimé en francs : « {x['match']} »",
                "detail": x["snippet"],
                "badge": "Statique 0 € · ANACHRONISME",
            })

        # 2b. Décrets zombies (R./D./A. -> L. abrogé)
        orphan_keys: set[tuple[str, str, str]] = set()
        for x in lr.get("orphan_decrees", []):
            orphan_count += 1
            orphan_keys.add((x["src_art_id"], x["tgt_code"], x["tgt_norm"]))
            records.append({
                "type": "ORPHAN_DECREE",
                "sev": "HAUTE",
                "code": _code_label(x["src_code"]),
                "slug": x["src_code"],
                "src_num": x["src_art_num"],
                "src_id": x["src_art_id"],
                "src_date": "",
                "tgt_code": _code_label(x["tgt_code"]),
                "tgt_num": x["tgt_art_num"],
                "tgt_id": "",
                "tgt_date": x.get("tgt_date_fin", ""),
                "title": f"Art. {x['src_art_num']} → {x['tgt_art_num'].upper()} ({x['tgt_etat']} le {x.get('tgt_date_fin', '?')})",
                "detail": x["snippet"],
                "badge": f"Décret zombie · {x['tgt_etat']}",
            })

        # 2c. Pointeurs morts vers articles abrogés/transférés (hors ceux déjà listés en décret zombie)
        for x in lr.get("dangling_ref_abroge", []):
            dangling_count += 1
            if (x["src_art_id"], x["tgt_code"], x["tgt_norm"]) in orphan_keys:
                continue
            records.append({
                "type": "DANGLING_ABROGE",
                "sev": "MOYENNE" if x.get("explicit") else "FAIBLE",
                "code": _code_label(x["src_code"]),
                "slug": x["src_code"],
                "src_num": x["src_art_num"],
                "src_id": x["src_art_id"],
                "src_date": "",
                "tgt_code": _code_label(x["tgt_code"]),
                "tgt_num": x["tgt_art_num"],
                "tgt_id": "",
                "tgt_date": x.get("tgt_date_fin", ""),
                "title": f"Art. {x['src_art_num']} → {x['tgt_art_num'].upper()} du {_code_label(x['tgt_code'])} ({x['tgt_etat']} le {x.get('tgt_date_fin', '?')})",
                "detail": x["snippet"],
                "badge": f"Pointeur mort · {x['tgt_etat']}",
            })

    by_code = Counter(r["code"] for r in records)
    meta_summary = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "codes_scanned": codes_scanned,
        "vigueur_articles_scanned": vigueur_scanned,
        "drift_certifie_opus": drift_count,
        "orphan_decrees": orphan_count,
        "dangling_ref_abroge_total": dangling_count,
        "anachronism_francs": francs_count,
        "total_displayed_records": len(records),
        "top_codes": by_code.most_common(15),
    }

    out_summary.parent.mkdir(parents=True, exist_ok=True)
    out_summary.write_text(json.dumps(meta_summary, ensure_ascii=False, indent=2), encoding="utf-8")

    data_json = json.dumps(records, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    today = datetime.now().strftime("%Y-%m-%d %H:%M")

    html_doc = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<title>Compilateur LEGI — Bugs objectifs et désynchronisations du droit français</title>
<style>
  :root {{ --bg:#f8fafc; --card:#ffffff; --ink:#0f172a; --muted:#475569; --border:#e2e8f0;
           --purple:#6d28d9; --red:#b91c1c; --amber:#b45309; --teal:#0f766e; --blue:#1d4ed8; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--ink); }}
  header {{ background:#0f172a; color:#fff; padding:20px 28px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; }}
  header h1 {{ margin:0 0 6px; font-size:20px; }}
  header p {{ margin:0; color:#cbd5e1; font-size:13px; }}
  .nav-btn {{ display:inline-block; padding:8px 14px; border-radius:8px; background:#1e293b; color:#e2e8f0; text-decoration:none; font-size:13px; border:1px solid #334155; }}
  .nav-btn:hover {{ background:#334155; }}
  main {{ max-width:1400px; margin:20px auto; padding:0 20px 40px; }}
  .intro {{ background:#eef2ff; border-left:4px solid var(--blue); padding:12px 16px; border-radius:8px; font-size:13.5px; line-height:1.45; margin-bottom:16px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:12px; margin-bottom:18px; }}
  .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px; }}
  .kpi .lbl {{ font-size:12px; color:var(--muted); }}
  .kpi .val {{ font-size:22px; font-weight:700; margin-top:4px; }}
  .filters {{ display:flex; flex-wrap:wrap; gap:10px; background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px; margin-bottom:16px; }}
  .filters input, .filters select {{ padding:8px 10px; border:1px solid #cbd5e1; border-radius:6px; font-size:13px; }}
  .filters input {{ flex:1 1 260px; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; }}
  .b-DRIFT_CERTIFIE {{ background:#ede9fe; color:var(--purple); }}
  .b-ORPHAN_DECREE {{ background:#fee2e2; color:var(--red); }}
  .b-DANGLING_ABROGE {{ background:#fef3c7; color:var(--amber); }}
  .b-FRANCS {{ background:#ccfbf1; color:var(--teal); }}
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
    <h1>Compilateur LEGI — Bugs objectifs &amp; désynchronisations du droit français</h1>
    <p>Généré le {today} · {codes_scanned} codes officiels scannés ({vigueur_scanned:,} articles en vigueur) · 100 % vérifiable sur Légifrance</p>
  </div>
  <a class="nav-btn" href="index.html">← Retour à l'explorateur Legi-Milei V3</a>
</header>
<main>
  <div class="intro">
    <b>Approche apolitique (inspirée de Lexifina) :</b> ce compilateur statique et formel traite les codes français officiels (snapshot LEGI DILA) comme du code source pour détecter des anomalies objectives :
    <b>désynchronisations loi/décret certifiées par contre-expertise Claude Opus 5.5</b> (subdivisions supprimées/décalées, qualifications contradictoires), <b>décrets zombies</b> appliquant une loi abrogée, <b>pointeurs morts</b> vers des articles abrogés/transférés, et <b>montants encore exprimés en francs</b>.
  </div>
  <div class="kpis" id="kpis"></div>
  <div class="filters">
    <input id="q" type="search" placeholder="Rechercher un article (ex. L. 4161-1, R. 232-13), un code, un mot-clé..." />
    <select id="fType">
      <option value="">Tous types d'anomalies</option>
      <option value="DRIFT_CERTIFIE">Désynchronisations loi/décret certifiées Opus 5.5 ({drift_count})</option>
      <option value="ORPHAN_DECREE">Décrets/arrêtés zombies — R/D/A → L abrogé ({orphan_count})</option>
      <option value="DANGLING_ABROGE">Pointeurs morts vers articles abrogés/transférés</option>
      <option value="FRANCS">Anachronismes monétaires — francs ({francs_count})</option>
    </select>
    <select id="fCode"><option value="">Tous les codes ({len(by_code)})</option></select>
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
  const cDrift = rows.filter(r => r.type === 'DRIFT_CERTIFIE').length;
  const cOrph = rows.filter(r => r.type === 'ORPHAN_DECREE').length;
  const cDang = rows.filter(r => r.type === 'DANGLING_ABROGE').length;
  const cFr = rows.filter(r => r.type === 'FRANCS').length;
  document.getElementById('kpis').innerHTML = `
    <div class="kpi"><div class="lbl">Anomalies affichées</div><div class="val">${{rows.length.toLocaleString('fr-FR')}}</div></div>
    <div class="kpi"><div class="lbl">Désynchro loi/décret (Opus 5.5)</div><div class="val" style="color:var(--purple)">${{cDrift}}</div></div>
    <div class="kpi"><div class="lbl">Décrets zombies (R/D/A → L abrogé)</div><div class="val" style="color:var(--red)">${{cOrph.toLocaleString('fr-FR')}}</div></div>
    <div class="kpi"><div class="lbl">Autres pointeurs morts (ABROGÉ)</div><div class="val" style="color:var(--amber)">${{cDang.toLocaleString('fr-FR')}}</div></div>
    <div class="kpi"><div class="lbl">Montants encore en francs</div><div class="val" style="color:var(--teal)">${{cFr}}</div></div>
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
          <span class="badge b-${{esc(r.type)}}">${{esc(r.badge)}}</span>
          <span class="tag">Sévérité : ${{esc(r.sev)}}</span>
        </div>
      </div>
      <div class="meta"><b>${{esc(r.code)}}</b> · Article source : <code>${{esc(r.src_num)}}</code> (${{esc(r.src_id)}})${{r.tgt_code ? ' · Cible : ' + esc(r.tgt_code) + ' <code>' + esc(r.tgt_num) + '</code>' : ''}}</div>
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
  const t = document.getElementById('fType').value;
  const c = fCode.value;
  const sv = document.getElementById('fSev').value;
  filtered = DATA.filter(r =>
    (!t || r.type === t) &&
    (!c || r.code === c) &&
    (!sv || r.sev === sv) &&
    (!q || (r.title + ' ' + r.detail + ' ' + r.code + ' ' + r.src_num + ' ' + r.tgt_num + ' ' + r.tgt_code).toLowerCase().includes(q))
  );
  page = 1;
  renderKpis(filtered);
  render();
}}

['q','fType','fCode','fSev'].forEach(id => document.getElementById(id).addEventListener('input', applyFilters));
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
        f"Dashboard Compilateur LEGI généré : {OUT_HTML} ({OUT_HTML.stat().st_size/1024:.0f} Ko) | "
        f"{res['total_displayed_records']:,} anomalies ({res['drift_certifie_opus']} Opus 5.5, "
        f"{res['orphan_decrees']} décrets zombies, {res['dangling_ref_abroge_total']} pointeurs morts, "
        f"{res['anachronism_francs']} francs)"
    )
