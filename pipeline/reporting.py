"""
Export et génération de rapports v2 :
- CSV complet (`reports/classifications_v2.csv`)
- Dashboard HTML interactif autonome (`reports/dashboard_v2.html`) avec recherche & filtres
- Rapport PDF modernisé par code (`reports/{code_slug}_v2.pdf`) via xhtml2pdf
"""
from __future__ import annotations
from collections import Counter, defaultdict
import csv
from datetime import datetime
import html as html_lib
import json
from pathlib import Path

from . import db
from .config import DB_PATH, REPORTS_DIR


def export_csv(out_path: Path | None = None, *, code_slug: str | None = None, db_path: Path = DB_PATH) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    target = out_path or (REPORTS_DIR / (f"{code_slug}_v2.csv" if code_slug else "classifications_v2.csv"))
    rows = db.effective_classifications(code_slug=code_slug, db_path=db_path)
    fields = [
        "code_slug",
        "code_titre",
        "section_id",
        "path",
        "title",
        "depth",
        "nb_articles",
        "nature_dominante",
        "pass_num",
        "provider",
        "model_used",
        "categorie",
        "confiance",
        "action_recommandee",
        "vehicule_juridique",
        "score_ordre_public",
        "score_bureaucratie",
        "score_substituabilite",
        "score_impact_economique",
        "public_impacte",
        "proposition_concrete",
        "drapeaux_json",
        "articles_cles_json",
        "base_legislative_json",
        "citations_externes_total",
        "citations_externes_max",
        "citations_internes_total",
        "juri_decisions_total",
        "juri_admin_count",
        "juri_judiciaire_count",
        "juri_constit_count",
        "alternative",
        "justification",
        "tokens_in",
        "tokens_out",
        "cache_read_tokens",
        "cost_usd",
    ]
    with target.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return target


def build_html_dashboard(
    out_path: Path | None = None,
    *,
    code_slug: str | None = None,
    db_path: Path = DB_PATH,
) -> Path:
    """Génère un explorateur HTML autonome (sans CDN) pour filtrer toutes les décisions v2."""
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    target = out_path or (REPORTS_DIR / (f"dashboard_{code_slug}_v2.html" if code_slug else "dashboard_v2.html"))
    rows = db.effective_classifications(code_slug=code_slug, db_path=db_path)
    stats = db.global_stats(db_path=db_path)

    compact_rows = []
    for r in rows:
        compact_rows.append({
            "slug": r["code_slug"],
            "code": r["code_titre"],
            "id": r["section_id"],
            "title": r["title"],
            "path": r["path"],
            "arts": r["nb_articles"],
            "nat": r["nature_dominante"],
            "pass": r["pass_num"],
            "model": r["model_used"],
            "cat": r["categorie"],
            "conf": r["confiance"],
            "act": r["action_recommandee"],
            "veh": r["vehicule_juridique"],
            "s_op": r["score_ordre_public"],
            "s_bu": r["score_bureaucratie"],
            "s_su": r["score_substituabilite"],
            "s_imp": r.get("score_impact_economique"),
            "pub": r.get("public_impacte") or "",
            "prop": r.get("proposition_concrete") or "",
            "flags": json.loads(r["drapeaux_json"] or "[]"),
            "keys": json.loads(r["articles_cles_json"] or "[]"),
            "base_l": json.loads(r.get("base_legislative_json") or "[]"),
            "cit_ext": int(r.get("citations_externes_total") or 0),
            "cit_ext_max": int(r.get("citations_externes_max") or 0),
            "cit_int": int(r.get("citations_internes_total") or 0),
            "juri": int(r.get("juri_decisions_total") or 0),
            "juri_adm": int(r.get("juri_admin_count") or 0),
            "juri_jud": int(r.get("juri_judiciaire_count") or 0),
            "juri_cc": int(r.get("juri_constit_count") or 0),
            "alt": r["alternative"],
            "just": r["justification"],
        })

    data_json = json.dumps(compact_rows, ensure_ascii=False).replace("</", "<\\/")
    today = datetime.now().strftime("%Y-%m-%d %H:%M")

    html_doc = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<title>Simplification libérale du droit français — Propositions d'allègement (Grille Milei)</title>
<style>
  :root {{ --bg:#f8fafc; --card:#ffffff; --ink:#0f172a; --muted:#475569; --border:#e2e8f0;
           --green:#15803d; --amber:#b45309; --red:#b91c1c; --blue:#1d4ed8; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--ink); }}
  header {{ background:#0f172a; color:#fff; padding:20px 28px; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; }}
  header h1 {{ margin:0 0 6px; font-size:20px; }}
  header p {{ margin:0; color:#cbd5e1; font-size:13px; }}
  .nav-btn {{ display:inline-block; padding:8px 14px; border-radius:8px; background:#1e293b; color:#e2e8f0; text-decoration:none; font-size:13px; border:1px solid #334155; }}
  .nav-btn:hover {{ background:#334155; }}
  main {{ max-width:1400px; margin:20px auto; padding:0 20px 40px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; margin-bottom:18px; }}
  .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px; }}
  .kpi .lbl {{ font-size:12px; color:var(--muted); }}
  .kpi .val {{ font-size:22px; font-weight:700; margin-top:4px; }}
  .filters {{ display:flex; flex-wrap:wrap; gap:10px; background:var(--card); border:1px solid var(--border);
              border-radius:10px; padding:14px; margin-bottom:16px; }}
  .filters input, .filters select {{ padding:8px 10px; border:1px solid #cbd5e1; border-radius:6px; font-size:13px; }}
  .filters input {{ flex:1 1 240px; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; }}
  .b-INDISPENSABLE {{ background:#dcfce7; color:var(--green); }}
  .b-FACULTATIF {{ background:#fef3c7; color:var(--amber); }}
  .b-A_SUPPRIMER {{ background:#fee2e2; color:var(--red); }}
  .tag {{ display:inline-block; padding:1px 6px; margin:1px 3px 1px 0; border-radius:4px; background:#e2e8f0; font-size:11px; color:#334155; }}
  .card-item {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px 16px; margin-bottom:10px; }}
  .card-head {{ display:flex; justify-content:space-between; align-items:flex-start; gap:12px; flex-wrap:wrap; }}
  .card-title {{ font-weight:700; font-size:15px; }}
  .meta {{ font-size:12px; color:var(--muted); margin:4px 0 8px; }}
  .just {{ font-size:13.5px; line-height:1.45; margin:6px 0; }}
  .scores {{ font-size:12px; color:#334155; margin-top:6px; }}
  .pager {{ display:flex; gap:10px; align-items:center; justify-content:center; margin-top:16px; }}
  button {{ padding:6px 12px; border:1px solid #cbd5e1; border-radius:6px; background:#fff; cursor:pointer; }}
  button:disabled {{ opacity:0.4; cursor:default; }}
</style>
</head>
<body>
<header>
  <div>
    <h1><span style="display:inline-block;font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:3px 9px;border-radius:999px;background:#7c2d12;color:#fed7aa;vertical-align:middle;margin-right:8px">Volet libéral · Propositions</span>Simplification libérale du droit français (Grille Milei)</h1>
    <p>Généré le {today} · {len(compact_rows):,} sections classifiées · Coût API cumulé : ${stats['total_spent_usd']:.2f} · Passe 2 frontier : {stats['pass2_sections']:,} sections</p>
  </div>
  <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
    <a class="nav-btn" style="background:#064e3b;border-color:#10b981;color:#d1fae5" href="linter.html">🔎 Erreurs objectives (Apolitique)</a>
    <a class="nav-btn" style="background:#064e3b;border-color:#10b981;color:#d1fae5" href="proofs.html">📐 Contradictions &amp; vides (Apolitique)</a>
    <a class="nav-btn" style="background:#064e3b;border-color:#10b981;color:#d1fae5" href="axioms.html">⚖️ Flou &amp; contentieux (Apolitique)</a>
  </div>
</header>
<main>
  <div style="background:#fff7ed;border-left:4px solid #c2410c;padding:11px 16px;border-radius:8px;font-size:13.5px;line-height:1.45;margin-bottom:16px;color:#431407">
    <b>Volet propositions de simplification libérale :</b> cette vue présente des pistes politiques d'allègement normatif (grille d'inspiration Milei : <i>À supprimer</i>, <i>Facultatif</i>, <i>Indispensable</i>).
    Pour la partie strictement <b>technique, objective et apolitique</b> (erreurs à corriger, contradictions prouvées, décrets manquants), utilisez les 3 onglets verts <b>Apolitique</b> ci-dessus.
  </div>
  <div class="kpis" id="kpis"></div>
  <div class="filters">
    <input id="q" type="search" placeholder="Rechercher un titre, article, justification, code..." />
    <select id="fCode"><option value="">Tous les codes</option></select>
    <select id="fCat">
      <option value="">Toutes catégories</option>
      <option value="A_SUPPRIMER">À supprimer</option>
      <option value="FACULTATIF">Facultatif</option>
      <option value="INDISPENSABLE">Indispensable</option>
    </select>
    <select id="fVeh">
      <option value="">Tous véhicules juridiques</option>
      <option value="DECRET_AUTONOME">Décret autonome / texte caduc (exécutif seul)</option>
      <option value="DECRET_APPLICATION_ALLEGEMENT">Décret d'application — allègement à loi constante</option>
      <option value="LOI_PUIS_DECRET">Loi puis Décret (abroger l'article L. d'abord)</option>
      <option value="LOI_ORDINAIRE">Loi ordinaire (art. 34 Const.)</option>
      <option value="LOI_ORGANIQUE">Loi organique</option>
      <option value="NEGOCIATION_UE">Négociation UE</option>
      <option value="REVISION_CONSTITUTIONNELLE">Révision constitutionnelle</option>
      <option value="AUCUN">Aucun (conserver)</option>
    </select>
    <select id="fAct">
      <option value="">Toutes actions</option>
      <option value="ABROGER">Abroger</option>
      <option value="RENDRE_SUPPLETIF">Rendre supplétif (accord / contrat)</option>
      <option value="FUSIONNER_DROIT_COMMUN">Fusionner droit commun</option>
      <option value="DECLASSER_REGLEMENTAIRE">Déclasser réglementaire</option>
      <option value="SIMPLIFIER_REDACTION">Simplifier rédaction</option>
      <option value="CONSERVER">Conserver</option>
    </select>
    <select id="fPass">
      <option value="">Passes 1 &amp; 2</option>
      <option value="2">Passe 2 (frontier uniquement)</option>
      <option value="1">Passe 1 uniquement</option>
    </select>
    <select id="fJuri">
      <option value="">Toute jurisprudence</option>
      <option value="any">Avec jurisprudence (≥ 1 déc.)</option>
      <option value="high">Fort contentieux (≥ 20 déc.)</option>
      <option value="constit">Contrôle Conseil constitutionnel / QPC</option>
      <option value="zero">0 décision (signal droit peu contentieux / mort)</option>
    </select>
    <select id="fPub">
      <option value="">Tous publics impactés</option>
      <option value="PME_TPE">PME / TPE</option>
      <option value="PARTICULIERS">Particuliers</option>
      <option value="GRANDES_ENTREPRISES">Grandes entreprises</option>
      <option value="COLLECTIVITES">Collectivités</option>
      <option value="ADMINISTRATION">Administration</option>
      <option value="SECTEUR_REGULE">Secteur régulé</option>
      <option value="TOUS">Tous</option>
    </select>
    <select id="fSort">
      <option value="imp">Tri : Impact économique décroissant (V3.5)</option>
      <option value="conf">Tri : Confiance décroissante</option>
      <option value="juri">Tri : Jurisprudence (contentieux décroissant)</option>
      <option value="cit_ext">Tri : Risque de cascade (citations externes)</option>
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
const codes = [...new Set(DATA.map(d => d.code))].sort();
codes.forEach(c => {{ const o = document.createElement('option'); o.value = c; o.textContent = c; fCode.appendChild(o); }});

function esc(s) {{ return String(s||'').replace(/[&<>"]/g, m => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[m])); }}

function renderKpis(rows) {{
  const n = rows.length || 1;
  const cI = rows.filter(r => r.cat === 'INDISPENSABLE').length;
  const cF = rows.filter(r => r.cat === 'FACULTATIF').length;
  const cS = rows.filter(r => r.cat === 'A_SUPPRIMER').length;
  const loi = rows.filter(r => r.veh === 'LOI_ORDINAIRE' || r.veh === 'LOI_ORGANIQUE' || r.veh === 'LOI_PUIS_DECRET').length;
  const allg = rows.filter(r => r.veh === 'DECRET_APPLICATION_ALLEGEMENT').length;
  const auto = rows.filter(r => r.veh === 'DECRET_AUTONOME').length;
  const juriAny = rows.filter(r => (r.juri || 0) > 0).length;
  const juriCc = rows.filter(r => (r.juri_cc || 0) > 0).length;
  document.getElementById('kpis').innerHTML = `
    <div class="kpi"><div class="lbl">Sections filtrées</div><div class="val">${{rows.length.toLocaleString('fr-FR')}}</div></div>
    <div class="kpi"><div class="lbl">À supprimer</div><div class="val" style="color:var(--red)">${{cS}} (${{(cS*100/n).toFixed(1)}}%)</div></div>
    <div class="kpi"><div class="lbl">Facultatif</div><div class="val" style="color:var(--amber)">${{cF}} (${{(cF*100/n).toFixed(1)}}%)</div></div>
    <div class="kpi"><div class="lbl">Indispensable</div><div class="val" style="color:var(--green)">${{cI}} (${{(cI*100/n).toFixed(1)}}%)</div></div>
    <div class="kpi"><div class="lbl">Loi requise (L. / Loi→Décret)</div><div class="val" style="color:var(--blue)">${{loi}} (${{(loi*100/n).toFixed(1)}}%)</div></div>
    <div class="kpi"><div class="lbl">Allègement décret (loi const.)</div><div class="val">${{allg}} (${{(allg*100/n).toFixed(1)}}%)</div></div>
    <div class="kpi"><div class="lbl">Citées en jurisprudence</div><div class="val" style="color:#6d28d9">${{juriAny}} (${{(juriAny*100/n).toFixed(1)}}% · CC: ${{juriCc}})</div></div>
  `;
}}

function render() {{
  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  page = Math.min(page, totalPages);
  const slice = filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
  const srtLbl = document.getElementById('fSort').selectedOptions[0].textContent;
  document.getElementById('count').textContent = `${{filtered.length}} résultats (${{srtLbl}})`;
  document.getElementById('pageInfo').textContent = `Page ${{page}} / ${{totalPages}}`;
  document.getElementById('prev').disabled = page <= 1;
  document.getElementById('next').disabled = page >= totalPages;

  document.getElementById('list').innerHTML = slice.map(r => `
    <div class="card-item">
      <div class="card-head">
        <div class="card-title">${{esc(r.title)}}</div>
        <div>
          <span class="badge b-${{esc(r.cat)}}">${{esc(r.cat)}} · ${{r.conf}}%</span>
          <span class="tag">${{esc(r.act)}}</span>
          <span class="tag">${{esc(r.veh)}}</span>
          <span class="tag">P${{r.pass}} · ${{esc(r.model)}}</span>
        </div>
      </div>
      <div class="meta"><b>${{esc(r.code)}}</b> · ${{esc(r.path)}} · <code>${{esc(r.id)}}</code> · ${{r.arts}} art. (${{esc(r.nat)}})</div>
      <div class="just">${{esc(r.just)}}</div>
      ${{r.prop ? `<div style="margin:6px 0;padding:7px 10px;background:#fff7ed;border-left:3px solid #ea580c;border-radius:4px;font-size:13px"><b>Proposition concrète :</b> ${{esc(r.prop)}}</div>` : ''}}
      <div class="scores">
        <b>Scores (1-5) :</b> Ordre public=${{r.s_op}} · Bureaucratie=${{r.s_bu}} · Substituabilité=${{r.s_su}}${{r.s_imp ? ' · <b>Impact éco=' + r.s_imp + '</b>' : ''}}${{r.pub ? ' · <b>Public :</b> ' + esc(r.pub) : ''}}
        · <b>Alternative :</b> ${{esc(r.alt)}}
        ${{r.keys.length ? ' · <b>Articles clés :</b> ' + r.keys.map(esc).join(', ') : ''}}
        ${{r.base_l.length ? ' · <b>Base législative L. liée :</b> ' + r.base_l.slice(0, 6).map(esc).join(', ') : ''}}
        ${{r.cit_ext > 0 ? ' · <b style="color:#b45309">Citations externes LEGI :</b> ' + r.cit_ext + ' (max ' + r.cit_ext_max + '/art., internes ' + r.cit_int + ')' : ''}}
        ${{r.juri > 0 ? ' · <b style="color:#6d28d9">Jurisprudence Open Data :</b> ' + r.juri.toLocaleString('fr-FR') + ' (CE/CAA ' + r.juri_adm.toLocaleString('fr-FR') + ' · Judic. ' + r.juri_jud.toLocaleString('fr-FR') + ' · CC ' + r.juri_cc + ')' : ''}}
      </div>
      <div style="margin-top:6px">${{r.flags.map(f => `<span class="tag">${{esc(f)}}</span>`).join('')}}</div>
    </div>
  `).join('');
}}

function applyFilters() {{
  const q = document.getElementById('q').value.trim().toLowerCase();
  const c = fCode.value;
  const cat = document.getElementById('fCat').value;
  const veh = document.getElementById('fVeh').value;
  const act = document.getElementById('fAct').value;
  const pas = document.getElementById('fPass').value;
  const jur = document.getElementById('fJuri').value;
  const pub = document.getElementById('fPub').value;
  const srt = document.getElementById('fSort').value;
  filtered = DATA.filter(r =>
    (!c || r.code === c) &&
    (!cat || r.cat === cat) &&
    (!veh || r.veh === veh) &&
    (!act || r.act === act) &&
    (!pas || String(r.pass) === pas) &&
    (!pub || r.pub === pub) &&
    (!jur || (jur === 'any' && r.juri > 0) || (jur === 'high' && r.juri >= 20) || (jur === 'constit' && r.juri_cc > 0) || (jur === 'zero' && r.juri === 0)) &&
    (!q || (r.title + ' ' + r.path + ' ' + r.just + ' ' + (r.prop || '') + ' ' + r.code + ' ' + r.keys.join(' ')).toLowerCase().includes(q))
  ).sort((a, b) => srt === 'imp' ? (((b.s_imp || 0) - (a.s_imp || 0)) || ((b.conf || 0) - (a.conf || 0))) : srt === 'cit_ext' ? ((b.cit_ext || 0) - (a.cit_ext || 0)) : srt === 'juri' ? ((b.juri || 0) - (a.juri || 0)) : ((b.conf || 0) - (a.conf || 0)));
  page = 1;
  renderKpis(filtered);
  render();
}}

['q','fCode','fCat','fVeh','fAct','fPass','fJuri','fPub','fSort'].forEach(id => document.getElementById(id).addEventListener('input', applyFilters));
document.getElementById('prev').onclick = () => {{ if (page > 1) {{ page--; render(); }} }};
document.getElementById('next').onclick = () => {{ page++; render(); }};
applyFilters();
</script>
</body>
</html>"""

    target.write_text(html_doc, encoding="utf-8")
    return target


def build_pdf_report(code_slug: str, *, out_path: Path | None = None, db_path: Path = DB_PATH) -> Path:
    """Génère le rapport PDF v2 d'un code (modèles réels, coût exact, véhicules juridiques)."""
    from xhtml2pdf import pisa

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    rows = db.effective_classifications(code_slug=code_slug, db_path=db_path)
    if not rows:
        raise ValueError(f"Aucune classification valide trouvée en base pour {code_slug}.")

    code_titre = rows[0]["code_titre"]
    target = out_path or (REPORTS_DIR / f"{code_slug}_v2.pdf")
    today = datetime.now().strftime("%d/%m/%Y")

    n_total = len(rows)
    by_cat = defaultdict(list)
    models_used = Counter()
    vehicles = Counter()
    actions = Counter()
    total_cost = 0.0
    for r in rows:
        by_cat[r["categorie"]].append(r)
        models_used[r["model_used"]] += 1
        vehicles[r["vehicule_juridique"]] += 1
        actions[r["action_recommandee"]] += 1
        total_cost += float(r["cost_usd"] or 0.0)

    n_i = len(by_cat["INDISPENSABLE"])
    n_f = len(by_cat["FACULTATIF"])
    n_s = len(by_cat["A_SUPPRIMER"])
    models_str = ", ".join(f"{m} ({n})" for m, n in models_used.most_common())

    css = """
    @page { size: A4; margin: 16mm; }
    body { font-family: Helvetica, Arial, sans-serif; font-size: 9pt; color: #1a1a1a; line-height: 1.35; }
    h1 { font-size: 17pt; color: #0f172a; border-bottom: 2px solid #1d4ed8; padding-bottom: 4pt; }
    h2 { font-size: 12pt; color: #0f172a; margin-top: 14pt; padding: 4pt 8pt; background: #eef2ff; border-left: 4px solid #1d4ed8; }
    h4 { font-size: 9.5pt; margin: 8pt 0 2pt; }
    .kpi { background: #f8fafc; padding: 8pt; border-left: 3px solid #1d4ed8; margin: 8pt 0; }
    .meta { font-size: 8pt; color: #475569; }
    .just { font-size: 8.5pt; text-align: justify; margin: 2pt 0 6pt; }
    table { border-collapse: collapse; width: 100%; font-size: 8.5pt; margin-top: 6pt; }
    th, td { border: 1px solid #cbd5e1; padding: 4pt 6pt; text-align: left; }
    th { background: #eef2ff; }
    """

    def esc(s: str) -> str:
        clean = (
            (s or "")
            .replace("\u2192", "->")
            .replace("\u2212", "-")
            .replace("\u2011", "-")
            .replace("\u2015", "-")
            .replace("\u2265", ">=")
            .replace("\u2264", "<=")
        )
        return html_lib.escape(clean)
    parts = [
        f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>{css}</style></head><body>",
        f"<h1>{esc(code_titre)} — Audit Milei v2</h1>",
        f"<p class='meta'>Généré le {today} · Modèles : {esc(models_str)} · Coût API réel : ${total_cost:.2f}</p>",
        f"<div class='kpi'><b>{n_total} sections classifiées</b> — "
        f"<span style='color:#15803d'><b>INDISPENSABLE : {n_i} ({n_i*100/n_total:.1f}%)</b></span> · "
        f"<span style='color:#b45309'><b>FACULTATIF : {n_f} ({n_f*100/n_total:.1f}%)</b></span> · "
        f"<span style='color:#b91c1c'><b>À SUPPRIMER : {n_s} ({n_s*100/n_total:.1f}%)</b></span></div>",
        "<h2>Répartition par véhicule juridique (art. 21, 34 et 37 Constitution)</h2>",
        "<p class='meta'>Distinction entre loi requise (LOI_ORDINAIRE, LOI_PUIS_DECRET pour abroger un décret d'application), allègement réglementaire à loi constante (DECRET_APPLICATION_ALLEGEMENT) et règlement autonome / texte caduc (DECRET_AUTONOME).</p>",
        "<table><tr><th>Véhicule juridique</th><th>Sections</th><th>Part</th></tr>",
    ]
    for veh, cnt in vehicles.most_common():
        parts.append(f"<tr><td>{esc(veh)}</td><td>{cnt}</td><td>{cnt*100/n_total:.1f}%</td></tr>")
    parts.append("</table>")

    parts.append("<h2>Répartition par action recommandée</h2><table><tr><th>Action</th><th>Sections</th><th>Part</th></tr>")
    for act, cnt in actions.most_common():
        parts.append(f"<tr><td>{esc(act)}</td><td>{cnt}</td><td>{cnt*100/n_total:.1f}%</td></tr>")
    parts.append("</table>")

    for cat in ("A_SUPPRIMER", "FACULTATIF", "INDISPENSABLE"):
        items = sorted(by_cat[cat], key=lambda x: -(x["confiance"] or 0))
        parts.append(f"<h2>{esc(cat)} — {len(items)} sections</h2>")
        for r in items:
            flags = ", ".join(json.loads(r["drapeaux_json"] or "[]"))
            parts.append(
                f"<h4>[{r['confiance']}%] {esc(r['title'])} "
                f"<span class='meta'>({esc(r['action_recommandee'])} · {esc(r['vehicule_juridique'])})</span></h4>"
            )
            parts.append(
                f"<div class='meta'><code>{esc(r['section_id'])}</code> · {r['nb_articles']} art. · "
                f"P{r['pass_num']} ({esc(r['model_used'])}) · {esc(flags or 'aucun drapeau')}</div>"
            )
            parts.append(f"<div class='just'>{esc(r['justification'])}</div>")

    parts.append("</body></html>")
    html_str = "".join(parts)

    with target.open("wb") as f:
        res = pisa.CreatePDF(src=html_str, dest=f, encoding="utf-8")
    if res.err:
        raise RuntimeError(f"Erreur génération PDF ({res.err} erreurs)")
    return target
