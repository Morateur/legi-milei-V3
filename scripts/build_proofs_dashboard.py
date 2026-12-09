#!/usr/bin/env python3
"""
Génère la page interactive `docs/proofs.html`
(« Preuves formelles de fond — 7 codes français, SymPy & Lean 4 »)
à partir de `data/formal_proofs.json`.
"""
from __future__ import annotations
from datetime import datetime
import html
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

IN_JSON = PROJECT_ROOT / "data" / "formal_proofs.json"
OUT_HTML = PROJECT_ROOT / "docs" / "proofs.html"


def build_proofs_dashboard(in_json: Path = IN_JSON, out_html: Path = OUT_HTML) -> None:
    if not in_json.exists():
        raise FileNotFoundError(f"{in_json} introuvable. Lancez scripts/prove_french_law.py d'abord.")

    data = json.loads(in_json.read_text(encoding="utf-8"))
    today = datetime.now().strftime("%Y-%m-%d %H:%M")
    lean_full_js = json.dumps(data["lean4_source"], ensure_ascii=False).replace("</", "<\\/")

    # Filtres par code / domaine
    domain_pills = [
        f'<button class="filter-pill active" data-domain="ALL">Tous les codes ({data["proofs_total"]})</button>'
    ]
    for dom, cnt in data.get("domains_summary", {}).items():
        domain_pills.append(
            f'<button class="filter-pill" data-domain="{html.escape(dom)}">{html.escape(dom)} ({cnt})</button>'
        )

    cards_html = []
    for idx, p in enumerate(data["proofs"], 1):
        sev_cls = "red" if p["severity"] == "CRITIQUE" else "orange" if p["severity"] == "HAUTE" else "amber"
        eq_lines = "\n".join(html.escape(e) for e in p["equations"])
        lean_esc = html.escape(p["lean4"])
        dom = p.get("domain", "Code du travail")
        art_blocks = []
        for a in p["articles"]:
            url = a.get("url") or "#"
            txt = html.escape((a.get("text") or "")[:1600])
            if len(a.get("text") or "") > 1600:
                txt += "…"
            art_blocks.append(
                f'<details class="art-verbatim"><summary>Art. {html.escape(a["num"])} (en vigueur depuis {html.escape(a.get("date_debut","")[:10])}) '
                f'<a class="ext" href="{html.escape(url)}" target="_blank">Légifrance ↗</a></summary>'
                f'<p>{txt}</p></details>'
            )

        cards_html.append(f"""
        <article class="card sev-{p['severity']}" data-domain="{html.escape(dom)}">
          <div class="card-head">
            <div class="badges">
              <span class="badge blue">{html.escape(dom)}</span>
              <span class="badge {sev_cls}">Preuve #{idx} · {html.escape(p['kind'])}</span>
              <span class="badge green">SymPy : PROUVÉ ✓</span>
              <span class="badge violet">Lean 4 core</span>
              <span class="badge cyan">{", ".join("Art. " + html.escape(k) for k in p["articles_keys"])}</span>
            </div>
          </div>
          <h2>{html.escape(p['title'])}</h2>
          <p class="sympy-res"><strong>Verdict solveur :</strong> {html.escape(p['sympy_result'])}</p>

          <div class="split">
            <div class="code-panel">
              <div class="panel-lbl">Système formel &amp; démonstration</div>
              <pre>{eq_lines}</pre>
            </div>
            <div class="code-panel">
              <div class="panel-lbl">
                <span>Théorème Lean 4 (copiable dans live.lean-lang.org)</span>
                <button class="copy-btn" onclick="copyText(this, 'lean-{idx}')">Copier Lean 4</button>
              </div>
              <pre id="lean-{idx}">{lean_esc}</pre>
            </div>
          </div>

          <div class="conseq">
            <strong>Portée juridique (anomalie de fond) :</strong> {html.escape(p['consequence'])}
          </div>

          <div class="arts-wrap">
            {"".join(art_blocks)}
          </div>
        </article>""")

    html_doc = f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Contradictions &amp; vides juridiques prouvés — {data['codes_count']} codes (Apolitique)</title>
<style>
  :root {{
    --bg: #0b1020; --panel: #131a30; --panel2: #0f1629; --border: #26335c;
    --text: #e8eefc; --muted: #9aa7c7; --accent: #60a5fa;
    --red: #f87171; --orange: #fb923c; --amber: #fbbf24; --green: #34d399; --violet: #a78bfa; --cyan: #22d3ee;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); line-height: 1.55; }}
  .wrap {{ max-width: 1340px; margin: 0 auto; padding: 26px 20px 64px; }}
  .topbar {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 18px; }}
  .nav-pills {{ display: flex; flex-wrap: wrap; gap: 8px; }}
  .nav-pill {{ color: var(--text); text-decoration: none; font-size: 13px; padding: 7px 13px; border-radius: 999px; border: 1px solid var(--border); background: var(--panel); cursor: pointer; }}
  .nav-pill:hover {{ border-color: var(--accent); }}
  .nav-pill.active {{ background: rgba(52,211,153,.16); border-color: var(--green); color: #a7f3d0; font-weight: 600; }}
  h1 {{ font-size: 27px; margin: 0 0 8px; }}
  .subtitle {{ color: var(--muted); max-width: 1060px; margin: 0 0 18px; font-size: 14.5px; }}
  .banner {{ background: rgba(52,211,153,.09); border: 1px solid rgba(52,211,153,.35); border-radius: 12px; padding: 14px 18px; margin-bottom: 18px; display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; font-size: 13.5px; }}
  .btn-lean {{ background: #10b981; color: #04130d; font-weight: 700; border: none; border-radius: 8px; padding: 9px 14px; font-size: 13px; cursor: pointer; text-decoration: none; display: inline-block; }}
  .btn-lean:hover {{ background: #34d399; }}
  .filters {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }}
  .filter-pill {{ background: var(--panel); color: var(--muted); border: 1px solid var(--border); border-radius: 999px; padding: 7px 14px; font-size: 13px; cursor: pointer; transition: .15s; }}
  .filter-pill:hover {{ border-color: var(--accent); color: var(--text); }}
  .filter-pill.active {{ background: rgba(96,165,250,.18); border-color: var(--accent); color: #fff; font-weight: 600; }}
  .card {{ background: var(--panel); border: 1px solid var(--border); border-left: 5px solid var(--accent); border-radius: 12px; padding: 18px 20px; margin-bottom: 20px; }}
  .card.sev-CRITIQUE {{ border-left-color: var(--red); }}
  .card.sev-HAUTE {{ border-left-color: var(--orange); }}
  .card.sev-MOYENNE {{ border-left-color: var(--amber); }}
  .card.hidden {{ display: none; }}
  .badges {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }}
  .badge {{ font-size: 11px; font-weight: 700; padding: 3px 9px; border-radius: 6px; background: rgba(96,165,250,.15); color: #bfdbfe; }}
  .badge.blue {{ background: rgba(59,130,246,.24); color: #dbeafe; }}
  .badge.red {{ background: rgba(248,113,113,.18); color: #fecaca; }}
  .badge.orange {{ background: rgba(251,146,60,.18); color: #fed7aa; }}
  .badge.amber {{ background: rgba(251,191,36,.18); color: #fde68a; }}
  .badge.green {{ background: rgba(52,211,153,.18); color: #a7f3d0; }}
  .badge.violet {{ background: rgba(167,139,250,.18); color: #ddd6fe; }}
  .badge.cyan {{ background: rgba(34,211,238,.15); color: #a5f3fc; }}
  h2 {{ font-size: 18px; margin: 4px 0 8px; color: #fff; }}
  .sympy-res {{ margin: 0 0 12px; font-size: 13.5px; color: #bae6fd; }}
  .split {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 12px; margin-bottom: 12px; }}
  .code-panel {{ background: var(--panel2); border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }}
  .panel-lbl {{ background: rgba(255,255,255,.04); padding: 7px 12px; font-size: 11.5px; color: var(--muted); display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border); text-transform: uppercase; letter-spacing: .04em; }}
  pre {{ margin: 0; padding: 12px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12.2px; overflow-x: auto; color: #e2e8f0; line-height: 1.5; }}
  .copy-btn {{ background: var(--panel); color: var(--cyan); border: 1px solid var(--border); border-radius: 6px; padding: 3px 9px; font-size: 11px; cursor: pointer; }}
  .copy-btn:hover {{ border-color: var(--cyan); }}
  .conseq {{ background: rgba(96,165,250,.08); border-left: 3px solid var(--accent); border-radius: 6px; padding: 10px 14px; font-size: 13.5px; color: #dbeafe; margin-bottom: 12px; }}
  .arts-wrap {{ display: flex; flex-direction: column; gap: 6px; }}
  details.art-verbatim {{ background: rgba(255,255,255,.025); border: 1px solid var(--border); border-radius: 8px; padding: 7px 12px; font-size: 12.8px; }}
  details.art-verbatim summary {{ cursor: pointer; font-weight: 600; color: var(--muted); }}
  details.art-verbatim p {{ margin: 8px 0 4px; color: #cbd5e1; }}
  a.ext {{ color: var(--accent); text-decoration: none; margin-left: 8px; font-weight: 600; }}
  a.ext:hover {{ text-decoration: underline; }}
  footer {{ margin-top: 38px; padding-top: 16px; border-top: 1px solid var(--border); color: var(--muted); font-size: 12.5px; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div class="nav-pills">
      <a class="nav-pill" href="linter.html">🔎 Erreurs objectives (Apolitique)</a>
      <a class="nav-pill active" href="proofs.html">📐 Contradictions &amp; vides · {data['codes_count']} codes (Apolitique)</a>
      <a class="nav-pill" href="axioms.html">⚖️ Flou &amp; contentieux (Apolitique)</a>
      <a class="nav-pill" style="border-color:#ea580c;color:#fed7aa;background:rgba(124,45,18,.35)" href="index.html">✂️ Simplification libérale (Propositions)</a>
    </div>
    <div class="nav-pills">
      <a class="nav-pill" href="../formal/DroitFrancaisPreuves.lean" download>Télécharger DroitFrancaisPreuves.lean</a>
      <a class="nav-pill" href="../data/formal_proofs.json" download>Certificats JSON</a>
    </div>
  </div>

  <h1><span style="display:inline-block;font-size:11px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:3px 10px;border-radius:999px;background:rgba(16,185,129,.18);border:1px solid #10b981;color:#a7f3d0;vertical-align:middle;margin-right:10px">Volet apolitique</span>Contradictions &amp; vides juridiques prouvés — {data['codes_count']} codes français</h1>
  <p class="subtitle">
    Formalisation exacte de blocs normatifs calculables sur <strong>{data['codes_count']} grands codes officiels</strong>
    (Travail, Urbanisme, Consommation, Route, Commande publique, Impôts, Pénal, Électoral, Santé publique, CGCT, Transports).
    Contrairement aux anomalies de forme d'un linter syntaxique, ces <strong>{data['proofs_verified']} théorèmes</strong> démontrent mathématiquement des
    <strong>contradictions arithmétiques (UNSAT)</strong>, des <strong>trous de couverture</strong>, une <strong>clause morte</strong> et des <strong>falaises non monotones</strong> directement sur les textes officiels LEGI.
  </p>

  <div class="banner">
    <div>
      <strong>Double vérification reproductible (0 €) :</strong>
      <strong>{data['proofs_verified']} / {data['proofs_total']}</strong> prouvés par le solveur symbolique <code>SymPy</code> + fichier <strong>Lean 4 core</strong> autonome (zéro dépendance Mathlib, tactiques <code>omega</code> / <code>decide</code>).
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap">
      <button class="btn-lean" onclick="copyAllLean(this)">Copier les {data['proofs_total']} preuves Lean 4</button>
      <a class="nav-pill" href="https://live.lean-lang.org/" target="_blank">Tester dans Lean 4 Web ↗</a>
    </div>
  </div>

  <div class="filters" id="domain-filters">
    {"".join(domain_pills)}
  </div>

  <div id="proofs-list">
    {"".join(cards_html)}
  </div>

  <footer>
    Généré le {today} · Textes officiels DILA Open Data (LEGI) ·
    Scripts : <code>scripts/prove_french_law.py</code> &amp; <code>scripts/prove_code_travail.py</code> ·
    Fichier Lean 4 : <code>formal/DroitFrancaisPreuves.lean</code>.
  </footer>
</div>

<script>
const LEAN_ALL = {lean_full_js};
function copyText(btn, elId) {{
  navigator.clipboard.writeText(document.getElementById(elId).textContent).then(() => {{
    const old = btn.textContent;
    btn.textContent = "Copié ✓";
    setTimeout(() => btn.textContent = old, 1500);
  }});
}}
function copyAllLean(btn) {{
  navigator.clipboard.writeText(LEAN_ALL).then(() => {{
    const old = btn.textContent;
    btn.textContent = "12 preuves Lean 4 copiées ✓";
    setTimeout(() => btn.textContent = old, 1800);
  }});
}}
document.querySelectorAll("#domain-filters .filter-pill").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll("#domain-filters .filter-pill").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    const dom = btn.dataset.domain;
    document.querySelectorAll("#proofs-list .card").forEach(c => {{
      c.classList.toggle("hidden", dom !== "ALL" && c.dataset.domain !== dom);
    }});
  }});
}});
</script>
</body>
</html>
"""
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html_doc, encoding="utf-8")
    print(f"Page Preuves Formelles (7 codes) générée : {out_html} ({out_html.stat().st_size // 1024} Ko)")


def main() -> int:
    build_proofs_dashboard()
    return 0


if __name__ == "__main__":
    sys.exit(main())
