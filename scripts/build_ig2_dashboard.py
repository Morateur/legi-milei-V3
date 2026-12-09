#!/usr/bin/env python3
"""
Génère le tableau de bord interactif `docs/ig2.html` (« Grammaire institutionnelle IG 2.0 & RegData France »)
à partir de `db/legi_ig2_regdata.json` (0 €, 69 codes officiels en vigueur).

Strictement rattaché au Volet Apolitique (mesures descriptives, factuelles et vérifiables sur Légifrance),
avec séparation visuelle nette par rapport au Volet Libéral (`docs/index.html`).
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

IG2_REPORT = PROJECT_ROOT / "db" / "legi_ig2_regdata.json"
OUT_HTML = PROJECT_ROOT / "docs" / "ig2.html"


def build_ig2_dashboard(
    *,
    ig2_path: Path = IG2_REPORT,
    out_html: Path = OUT_HTML,
) -> dict:
    data = json.loads(ig2_path.read_text(encoding="utf-8"))
    s = data.get("summary", {})
    dt = s.get("deontic_totals", {})
    by_code = data.get("by_code", [])
    entities = data.get("constitutive_entities", [])
    reports = data.get("parliament_reports", [])
    plans = data.get("strategies_plans_sample", [])
    fam_counts = s.get("constitutive_by_family", {})

    today = datetime.now().strftime("%Y-%m-%d %H:%M")

    # Barres Top 10 codes par volume de restrictions (RegData)
    top10_rest = by_code[:10]
    max_r = top10_rest[0]["restrictions_total"] if top10_rest else 1
    rest_bars_html = "\n".join(
        f'<div class="bar-row"><span class="bar-lbl" title="{r["code_label"]}">{r["code_label"][:34]}</span>'
        f'<div class="bar-track"><div class="bar-fill" style="width:{r["restrictions_total"]*100/max_r:.1f}%;background:linear-gradient(90deg,#0f766e,#0d9488)"></div></div>'
        f'<span class="bar-val">{r["restrictions_total"]:,}</span></div>'
        for r in top10_rest
    )

    # Barres Top 10 codes créateurs d'instances (Constitutif IG 2.0)
    top10_inst = sorted(by_code, key=lambda x: x["constitutive_instances"], reverse=True)[:10]
    max_i = top10_inst[0]["constitutive_instances"] if (top10_inst and top10_inst[0]["constitutive_instances"] > 0) else 1
    inst_bars_html = "\n".join(
        f'<div class="bar-row"><span class="bar-lbl" title="{r["code_label"]}">{r["code_label"][:34]}</span>'
        f'<div class="bar-track"><div class="bar-fill" style="width:{r["constitutive_instances"]*100/max_i:.1f}%;background:linear-gradient(90deg,#1d4ed8,#4f46e5)"></div></div>'
        f'<span class="bar-val">{r["constitutive_instances"]}</span></div>'
        for r in top10_inst
    )

    fam_pills = " ".join(
        f'<span class="pill">{k} <b>{v}</b></span>'
        for k, v in fam_counts.items()
    )

    codes_json = json.dumps(by_code, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    entities_json = json.dumps(entities, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    reports_json = json.dumps(reports + plans, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    html_doc = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<title>Grammaire institutionnelle (IG 2.0) &amp; RegData France — Audit descriptif (69 codes)</title>
<style>
  :root {{ --bg:#f8fafc; --card:#ffffff; --ink:#0f172a; --muted:#475569; --border:#e2e8f0;
           --teal:#0f766e; --blue:#1d4ed8; --amber:#b45309; --red:#b91c1c; --purple:#6d28d9; --slate:#334155; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--ink); }}
  header {{ background:#0f172a; color:#fff; padding:20px 28px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; }}
  header h1 {{ margin:0 0 6px; font-size:20px; }}
  header p {{ margin:0; color:#cbd5e1; font-size:13px; }}
  .nav-btn {{ display:inline-block; padding:8px 14px; border-radius:8px; background:#1e293b; color:#e2e8f0; text-decoration:none; font-size:13px; border:1px solid #334155; }}
  .nav-btn:hover {{ background:#334155; }}
  main {{ max-width:1400px; margin:20px auto; padding:0 20px 44px; }}
  .intro {{ background:#ecfdf5; border-left:4px solid #059669; padding:12px 16px; border-radius:8px; font-size:13.5px; line-height:1.5; margin-bottom:16px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(175px,1fr)); gap:12px; margin-bottom:16px; }}
  .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px; }}
  .kpi .lbl {{ font-size:12px; color:var(--muted); }}
  .kpi .val {{ font-size:22px; font-weight:700; margin-top:4px; }}
  .kpi .sub {{ font-size:11px; color:var(--muted); margin-top:3px; }}
  .grid2 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:14px; margin-bottom:16px; }}
  .panel {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }}
  .panel h3 {{ margin:0 0 10px; font-size:13px; color:var(--slate); text-transform:uppercase; letter-spacing:0.03em; }}
  .bar-row {{ display:grid; grid-template-columns:220px 1fr 56px; align-items:center; gap:8px; margin-bottom:5px; font-size:12px; }}
  .bar-lbl {{ white-space:nowrap; overflow:hidden; text-overflow:ellipsis; color:var(--ink); }}
  .bar-track {{ height:8px; background:#e2e8f0; border-radius:999px; overflow:hidden; }}
  .bar-fill {{ height:100%; border-radius:999px; }}
  .bar-val {{ text-align:right; font-weight:700; color:var(--slate); }}
  .pill {{ display:inline-block; padding:3px 9px; margin:3px 4px 3px 0; border-radius:999px; background:#f1f5f9; border:1px solid #cbd5e1; font-size:12px; }}
  .tabs {{ display:flex; gap:8px; flex-wrap:wrap; margin:18px 0 12px; }}
  .tab-btn {{ padding:9px 15px; border-radius:8px; border:1px solid #cbd5e1; background:#fff; cursor:pointer; font-weight:600; font-size:13px; color:var(--slate); }}
  .tab-btn.active {{ background:#065f46; color:#fff; border-color:#065f46; }}
  .filters {{ display:flex; flex-wrap:wrap; gap:10px; background:var(--card); border:1px solid var(--border); border-radius:10px; padding:12px; margin-bottom:14px; }}
  .filters input, .filters select {{ padding:8px 10px; border:1px solid #cbd5e1; border-radius:6px; font-size:13px; }}
  .filters input {{ flex:1 1 260px; }}
  table {{ width:100%; border-collapse:collapse; background:var(--card); border:1px solid var(--border); border-radius:10px; overflow:hidden; font-size:12.5px; }}
  th, td {{ padding:9px 10px; border-bottom:1px solid var(--border); text-align:left; }}
  th {{ background:#f1f5f9; font-weight:700; color:var(--slate); cursor:pointer; user-select:none; white-space:nowrap; }}
  th:hover {{ background:#e2e8f0; }}
  td.num, th.num {{ text-align:right; font-variant-numeric:tabular-nums; }}
  tr:hover td {{ background:#f8fafc; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:12px 14px; margin-bottom:8px; }}
  .card-head {{ display:flex; justify-content:space-between; align-items:flex-start; gap:8px; flex-wrap:wrap; }}
  .card-title {{ font-weight:700; font-size:14px; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; background:#dcfce7; color:#166534; }}
  .badge-b {{ background:#dbeafe; color:#1e40af; }}
  .badge-a {{ background:#fef3c7; color:#92400e; }}
  .meta {{ font-size:12px; color:var(--muted); margin:4px 0 6px; }}
  .detail {{ font-size:13px; line-height:1.45; color:#1e293b; background:#f8fafc; border-left:3px solid #cbd5e1; padding:7px 10px; border-radius:4px; }}
  .links {{ margin-top:6px; font-size:12px; }}
  .links a {{ color:var(--blue); text-decoration:none; font-weight:600; }}
  .links a:hover {{ text-decoration:underline; }}
  .hidden {{ display:none; }}
</style>
</head>
<body>
<header>
  <div>
    <h1><span style="display:inline-block;font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:3px 9px;border-radius:999px;background:#065f46;color:#a7f3d0;vertical-align:middle;margin-right:8px">Volet apolitique · Analyse structurelle</span>Grammaire institutionnelle (IG 2.0) &amp; RegData France</h1>
    <p>Généré le {today} · {s.get('codes_scanned', 0)} codes officiels ({s.get('articles_scanned', 0):,} articles · {s.get('words_total', 0):,} mots) · Crawford &amp; Ostrom / IG 2.0 × RegData (0 €)</p>
  </div>
  <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <a class="nav-btn" style="background:#064e3b;border-color:#10b981;color:#d1fae5" href="linter.html">🔧 Erreurs &amp; TNC/KALI (Apolitique)</a>
    <a class="nav-btn" style="background:#064e3b;border-color:#10b981;color:#d1fae5" href="proofs.html">📐 Contradictions &amp; vides (Apolitique)</a>
    <a class="nav-btn" style="background:#064e3b;border-color:#10b981;color:#d1fae5" href="axioms.html">⚖️ Flou &amp; contentieux (Apolitique)</a>
    <a class="nav-btn" style="background:#7c2d12;border-color:#ea580c;color:#fed7aa" href="index.html">✂️ Simplification libérale (Propositions)</a>
  </div>
</header>
<main>
  <div class="intro">
    <b>Mesure descriptive et neutre inspirée de l'Institutional Grammar 2.0 (Crawford, Ostrom, Frantz &amp; Siddiki) et de RegData (Mercatus Center) :</b>
    décomposition automatique des 69 codes français en vigueur selon trois axes objectifs :
    (1) <b>Indice déontique RegData</b> (obligations <code>MUST</code>, interdictions <code>MUST_NOT</code>, autorisations préalables <code>PRIOR_AUTH</code>, permissions <code>MAY</code>, clauses supplétives et acteurs ciblés),
    (2) <b>Règles constitutives IG 2.0</b> (recensement des commissions, conseils, comités, agences, fonds et autorités institués par les codes),
    (3) <b>Obligations programmatiques sans sanction explicite</b> (<code>D = MUST, O = Ø</code> : rapports obligatoires au Parlement, plans et stratégies).
    Export brut ouvert : <code>data/ig2_regdata_summary.json</code>.
  </div>

  <div class="kpis">
    <div class="kpi"><div class="lbl">Restrictions déontiques (RegData)</div><div class="val" style="color:var(--teal)">{dt.get('restrictions_total', 0):,}</div><div class="sub">MUST {dt.get('must', 0):,} · MUST_NOT {dt.get('must_not', 0):,} · Agréments {dt.get('prior_auth', 0):,}</div></div>
    <div class="kpi"><div class="lbl">Densité normative moyenne</div><div class="val">{dt.get('restrictions_per_1000_words', 0)}</div><div class="sub">restrictions / 1 000 mots ({s.get('words_total', 0)/1e6:.1f} M mots)</div></div>
    <div class="kpi"><div class="lbl">Ratio contraignant (D)</div><div class="val" style="color:var(--red)">{dt.get('restrictiveness_pct', 0)} %</div><div class="sub">vs {dt.get('may', 0):,} permissions (MAY)</div></div>
    <div class="kpi"><div class="lbl">Charge secteur privé (A privé)</div><div class="val" style="color:var(--amber)">{dt.get('private_burden_pct', 0)} %</div><div class="sub">des articles restrictifs visent entreprises/citoyens</div></div>
    <div class="kpi"><div class="lbl">Clauses supplétives</div><div class="val" style="color:#166534">{dt.get('suppletive', 0):,}</div><div class="sub">« sauf convention / accord contraire »</div></div>
    <div class="kpi"><div class="lbl">Instances instituées (IG 2.0)</div><div class="val" style="color:var(--blue)">{s.get('constitutive_instances_total', 0):,}</div><div class="sub">commissions, comités, conseils, agences…</div></div>
    <div class="kpi"><div class="lbl">Rapports Parlement &amp; Plans (O = Ø)</div><div class="val" style="color:var(--purple)">{s.get('parliament_reports_no_sanction_total', 0) + s.get('strategies_plans_no_sanction_total', 0):,}</div><div class="sub">{s.get('parliament_reports_no_sanction_total', 0)} rapports · {s.get('strategies_plans_no_sanction_total', 0)} plans/stratégies</div></div>
  </div>

  <div class="grid2">
    <div class="panel">
      <h3>Top 10 codes par volume de restrictions (RegData France)</h3>
      {rest_bars_html}
    </div>
    <div class="panel">
      <h3>Top 10 codes créateurs d'instances (Règles constitutives IG 2.0)</h3>
      {inst_bars_html}
      <div style="margin-top:10px;line-height:1.7">{fam_pills}</div>
    </div>
  </div>

  <div class="tabs">
    <button class="tab-btn active" onclick="showTab('regdata', this)">📊 Classement RegData des 68 codes</button>
    <button class="tab-btn" onclick="showTab('entities', this)">🏛️ Instances créées ({len(entities)})</button>
    <button class="tab-btn" onclick="showTab('reports', this)">📜 Rapports Parlement &amp; Plans sans sanction ({len(reports) + len(plans)})</button>
  </div>

  <section id="tab-regdata">
    <div class="filters">
      <input id="qCode" type="search" placeholder="Filtrer un code (ex. travail, impôts, urbanisme, santé)..." oninput="renderTable()" />
      <select id="sortBy" onchange="renderTable()">
        <option value="restrictions_total">Trier par : Restrictions totales (RegData)</option>
        <option value="restrictions_per_1000_words">Trier par : Densité (/ 1 000 mots)</option>
        <option value="restrictiveness_pct">Trier par : % Contraignant (D)</option>
        <option value="prior_auth">Trier par : Autorisations préalables / agréments</option>
        <option value="private_burden_pct">Trier par : % Charge secteur privé (A)</option>
        <option value="constitutive_instances">Trier par : Instances créées (Constitutif)</option>
        <option value="suppletive">Trier par : Clauses supplétives</option>
      </select>
    </div>
    <div style="overflow-x:auto">
      <table>
        <thead>
          <tr>
            <th>Code officiel</th>
            <th class="num">Articles</th>
            <th class="num">Restrictions</th>
            <th class="num">Agréments / Auth.</th>
            <th class="num">Densité / 1k mots</th>
            <th class="num">% Contraignant</th>
            <th class="num">% Charge privée</th>
            <th class="num">Supplétives</th>
            <th class="num">Instances</th>
          </tr>
        </thead>
        <tbody id="tblBody"></tbody>
      </table>
    </div>
  </section>

  <section id="tab-entities" class="hidden">
    <div class="filters">
      <input id="qEnt" type="search" placeholder="Rechercher une commission, un conseil, un comité, une agence..." oninput="renderEntities()" />
      <select id="fFam" onchange="renderEntities()">
        <option value="">Toutes les familles d'instances</option>
      </select>
      <select id="fEntCode" onchange="renderEntities()">
        <option value="">Tous les codes</option>
      </select>
    </div>
    <div id="entCount" class="meta"></div>
    <div id="entList"></div>
  </section>

  <section id="tab-reports" class="hidden">
    <div class="filters">
      <input id="qRep" type="search" placeholder="Rechercher un rapport au Parlement, une stratégie nationale, un code..." oninput="renderReports()" />
      <select id="fRepKind" onchange="renderReports()">
        <option value="">Tous types (O = Ø)</option>
        <option value="RAPPORT_PARLEMENT_SANS_SANCTION">Rapports obligatoires au Parlement</option>
        <option value="PLAN_STRATEGIE_SANS_SANCTION">Plans / Stratégies / Schémas nationaux</option>
      </select>
    </div>
    <div id="repCount" class="meta"></div>
    <div id="repList"></div>
  </section>
</main>
<script>
const CODES_DATA = {codes_json};
const ENTITIES = {entities_json};
const REPORTS = {reports_json};

function esc(s) {{ return String(s||'').replace(/[&<>"]/g, m => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[m])); }}
function legiUrl(id) {{ return id ? 'https://www.legifrance.gouv.fr/codes/article_lc/' + encodeURIComponent(id) : ''; }}

function showTab(name, btn) {{
  ['regdata','entities','reports'].forEach(t => document.getElementById('tab-' + t).classList.toggle('hidden', t !== name));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
}}

function renderTable() {{
  const q = document.getElementById('qCode').value.trim().toLowerCase();
  const key = document.getElementById('sortBy').value;
  const rows = CODES_DATA
    .filter(r => !q || (r.code_label + ' ' + r.code_slug).toLowerCase().includes(q))
    .slice()
    .sort((a, b) => (b[key] || 0) - (a[key] || 0));
  document.getElementById('tblBody').innerHTML = rows.map(r => `
    <tr>
      <td><b>${{esc(r.code_label)}}</b></td>
      <td class="num">${{r.articles.toLocaleString('fr-FR')}}</td>
      <td class="num"><b>${{r.restrictions_total.toLocaleString('fr-FR')}}</b></td>
      <td class="num">${{r.prior_auth.toLocaleString('fr-FR')}}</td>
      <td class="num">${{r.restrictions_per_1000_words.toFixed(2)}}</td>
      <td class="num">${{r.restrictiveness_pct.toFixed(1)}} %</td>
      <td class="num">${{r.private_burden_pct.toFixed(1)}} %</td>
      <td class="num">${{r.suppletive.toLocaleString('fr-FR')}}</td>
      <td class="num">${{r.constitutive_instances}}</td>
    </tr>
  `).join('');
}}

// Init selects for entities
const fFam = document.getElementById('fFam');
[...new Set(ENTITIES.map(e => e.entity_family))].sort().forEach(f => {{
  const o = document.createElement('option'); o.value = f; o.textContent = f; fFam.appendChild(o);
}});
const fEntCode = document.getElementById('fEntCode');
[...new Set(ENTITIES.map(e => e.code_label))].sort().forEach(c => {{
  const o = document.createElement('option'); o.value = c; o.textContent = c; fEntCode.appendChild(o);
}});

function renderEntities() {{
  const q = document.getElementById('qEnt').value.trim().toLowerCase();
  const fam = fFam.value;
  const c = fEntCode.value;
  const rows = ENTITIES.filter(e =>
    (!fam || e.entity_family === fam) &&
    (!c || e.code_label === c) &&
    (!q || (e.entity_name + ' ' + e.code_label + ' ' + e.snippet + ' ' + e.art_num).toLowerCase().includes(q))
  );
  document.getElementById('entCount').textContent = `${{rows.length.toLocaleString('fr-FR')}} instances constitutives affichées (top 120 rendues)`;
  document.getElementById('entList').innerHTML = rows.slice(0, 120).map(e => `
    <div class="card">
      <div class="card-head">
        <div class="card-title">${{esc(e.entity_name)}}</div>
        <span class="badge badge-b">${{esc(e.entity_family)}}</span>
      </div>
      <div class="meta"><b>${{esc(e.code_label)}}</b> · Art. <code>${{esc(e.art_num)}}</code> (${{esc(e.art_id)}})</div>
      <div class="detail">${{esc(e.snippet)}}</div>
      <div class="links"><a href="${{legiUrl(e.art_id)}}" target="_blank" rel="noopener">↗ Voir art. ${{esc(e.art_num)}} sur Légifrance</a></div>
    </div>
  `).join('');
}}

function renderReports() {{
  const q = document.getElementById('qRep').value.trim().toLowerCase();
  const k = document.getElementById('fRepKind').value;
  const rows = REPORTS.filter(r =>
    (!k || r.kind === k) &&
    (!q || (r.code_label + ' ' + r.snippet + ' ' + r.art_num).toLowerCase().includes(q))
  );
  document.getElementById('repCount').textContent = `${{rows.length.toLocaleString('fr-FR')}} obligations programmatiques sans sanction (O = Ø) affichées (top 120 rendues)`;
  document.getElementById('repList').innerHTML = rows.slice(0, 120).map(r => `
    <div class="card">
      <div class="card-head">
        <div class="card-title">${{esc(r.code_label)}} — Art. ${{esc(r.art_num)}}</div>
        <span class="badge badge-a">${{r.kind === 'RAPPORT_PARLEMENT_SANS_SANCTION' ? 'Rapport au Parlement (O = Ø)' : 'Plan / Stratégie (O = Ø)'}}</span>
      </div>
      <div class="detail">${{esc(r.snippet)}}</div>
      <div class="links"><a href="${{legiUrl(r.art_id)}}" target="_blank" rel="noopener">↗ Voir art. ${{esc(r.art_num)}} sur Légifrance</a></div>
    </div>
  `).join('');
}}

renderTable();
renderEntities();
renderReports();
</script>
</body>
</html>"""

    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html_doc, encoding="utf-8")
    return s


if __name__ == "__main__":
    s = build_ig2_dashboard()
    print(
        f"Dashboard IG 2.0 / RegData généré : {OUT_HTML} ({OUT_HTML.stat().st_size/1024:.0f} Ko) | "
        f"Restrictions={s.get('deontic_totals',{}).get('restrictions_total',0):,} | "
        f"Instances={s.get('constitutive_instances_total',0):,}"
    )
