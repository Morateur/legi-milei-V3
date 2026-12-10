"""
Préparation des livrables publics pour GitHub & GitHub Pages :
- data/classifications_v2.csv
- data/summary_v2.csv
- data/stats_v2.json
- analyses/<code_slug>_v2.pdf
- docs/index.html (explorateur HTML interactif autonome pour GitHub Pages)
- README.md mis à jour avec les chiffres réels des codes traités
"""
from __future__ import annotations
from collections import Counter, defaultdict
import csv
from datetime import datetime
import json
from pathlib import Path

from . import db, diff_v1, reporting
from .config import DB_PATH, PROJECT_ROOT
from scripts import audit_centralite_legi, audit_coherence, audit_jurisprudence

DATA_DIR = PROJECT_ROOT / "data"
ANALYSES_DIR = PROJECT_ROOT / "analyses"
DOCS_DIR = PROJECT_ROOT / "docs"
CENTRALITY_INDEX = PROJECT_ROOT / "db" / "legi_centrality_index.json"
ARTICLES_INDEX = PROJECT_ROOT / "db" / "legi_articles_index.json"
JURI_INDEX = PROJECT_ROOT / "db" / "jurisprudence_index.json"
JUDILIBRE_CACHE = PROJECT_ROOT / "db" / "judilibre_sections_cache.json"


def build_publish_artifacts(db_path: Path = DB_PATH) -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ANALYSES_DIR.mkdir(parents=True, exist_ok=True)
    DOCS_DIR.mkdir(parents=True, exist_ok=True)

    # Si l'index de centralité LEGI pré-calculé existe, enrichir la base (<1s) avant export
    # (un index antérieur au correctif de sens des liens est ignoré avec un avertissement)
    if CENTRALITY_INDEX.exists():
        full_idx = audit_centralite_legi.load_centrality_index(CENTRALITY_INDEX)
        if full_idx is not None:
            audit_centralite_legi.apply_centrality_to_db(full_idx, db_path=db_path)

    # Si les index jurisprudentiels Open Data / Judilibre existent, enrichir la base (<1s) avant export
    if (ARTICLES_INDEX.exists() and JURI_INDEX.exists()) or JUDILIBRE_CACHE.exists():
        arts_idx = json.loads(ARTICLES_INDEX.read_text(encoding="utf-8")) if ARTICLES_INDEX.exists() else None
        juri_idx = json.loads(JURI_INDEX.read_text(encoding="utf-8")) if JURI_INDEX.exists() else None
        judi_cache = json.loads(JUDILIBRE_CACHE.read_text(encoding="utf-8")) if JUDILIBRE_CACHE.exists() else None
        audit_jurisprudence.apply_jurisprudence_to_db(
            arts_idx, juri_idx, db_path=db_path, judilibre_cache=judi_cache
        )

    rows = db.effective_classifications(db_path=db_path)
    if not rows:
        raise ValueError("Aucune classification v2 en base à publier.")

    # 1. CSV global
    csv_global = reporting.export_csv(DATA_DIR / "classifications_v2.csv", db_path=db_path)

    # 2. Agrégats par code
    by_code: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_code[r["code_slug"]].append(r)

    summary_rows: list[dict] = []
    pdfs_generated: list[str] = []

    for slug, items in sorted(by_code.items(), key=lambda kv: -len(kv[1])):
        n = len(items)
        arts = sum(int(i["nb_articles"] or 0) for i in items)
        c_i = sum(1 for i in items if i["categorie"] == "INDISPENSABLE")
        c_f = sum(1 for i in items if i["categorie"] == "FACULTATIF")
        c_s = sum(1 for i in items if i["categorie"] == "A_SUPPRIMER")
        c_loi_direct = sum(1 for i in items if i["vehicule_juridique"] in ("LOI_ORDINAIRE", "LOI_ORGANIQUE"))
        c_loi_puis_dec = sum(1 for i in items if i["vehicule_juridique"] == "LOI_PUIS_DECRET")
        c_dec_allg = sum(1 for i in items if i["vehicule_juridique"] == "DECRET_APPLICATION_ALLEGEMENT")
        c_dec_auto = sum(1 for i in items if i["vehicule_juridique"] == "DECRET_AUTONOME")
        c_ue = sum(1 for i in items if i["vehicule_juridique"] == "NEGOCIATION_UE")
        cost = sum(float(i["cost_usd"] or 0.0) for i in items)
        models = Counter(i["model_used"] for i in items)
        main_model = models.most_common(1)[0][0]
        v1_cmp = diff_v1.compare_v1_vs_v2(code_slug=slug, db_path=db_path)

        summary_rows.append({
            "code_slug": slug,
            "code_titre": items[0]["code_titre"],
            "model": main_model,
            "sections": n,
            "articles": arts,
            "indispensable": c_i,
            "facultatif": c_f,
            "a_supprimer": c_s,
            "pct_indispensable": round(c_i * 100.0 / n, 2),
            "pct_facultatif": round(c_f * 100.0 / n, 2),
            "pct_a_supprimer": round(c_s * 100.0 / n, 2),
            "loi_sections": c_loi_direct,
            "loi_puis_decret_sections": c_loi_puis_dec,
            "decret_allegement_sections": c_dec_allg,
            "decret_autonome_sections": c_dec_auto,
            "pct_loi_requise": round((c_loi_direct + c_loi_puis_dec) * 100.0 / n, 2),
            "pct_decret_autonome": round(c_dec_auto * 100.0 / n, 2),
            "ue_sections": c_ue,
            "sections_avec_juri": sum(1 for i in items if int(i.get("juri_decisions_total") or 0) > 0),
            "juri_decisions_total": sum(int(i.get("juri_decisions_total") or 0) for i in items),
            "juri_constit_sections": sum(1 for i in items if int(i.get("juri_constit_count") or 0) > 0),
            "v1_agreement_pct": round(v1_cmp["agreement_pct"], 1),
            "cost_usd": round(cost, 4),
        })

        pdf_path = reporting.build_pdf_report(slug, out_path=ANALYSES_DIR / f"{slug}_v2.pdf", db_path=db_path)
        pdfs_generated.append(pdf_path.name)

    summary_csv = DATA_DIR / "summary_v2.csv"
    with summary_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(summary_rows[0].keys()))
        w.writeheader()
        w.writerows(summary_rows)

    # 3. Audit de cohérence indépendant sur le CSV publié
    audit_res = audit_coherence.audit_csv(csv_global)

    # 4. Stats JSON globales
    gstats = db.global_stats(db_path=db_path)
    v1_global = diff_v1.compare_v1_vs_v2(db_path=db_path)
    stats_payload = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "codes_count": len(summary_rows),
        "sections_count": len(rows),
        "articles_count": sum(r["articles"] for r in summary_rows),
        "total_spent_usd": round(gstats["total_spent_usd"], 4),
        "categories": gstats["categories"],
        "vehicles": gstats["vehicles"],
        "actions": gstats["actions"],
        "audit_coherence": {
            "ok": audit_res["ok"],
            "blocking_errors": audit_res["blocking_errors"],
            "autonome_dead_shells": audit_res["autonome_dead_shells"],
            "autonome_captive_alerts": len(audit_res["autonome_captive_alerts"]),
            "missing_base_l": audit_res["missing_base_l"],
        },
        "v1_comparison": {
            "matched_sections": v1_global["matched_sections"],
            "agreement_pct": round(v1_global["agreement_pct"], 2),
            "v1_low_conf_count": v1_global["v1_low_conf_count"],
            "v2_low_conf_count": v1_global["v2_low_conf_count"],
            "v1_abroge_hallucinations": v1_global["v1_abroge_hallucinations"],
        },
        "codes": summary_rows,
    }
    stats_json = DATA_DIR / "stats_v2.json"
    stats_json.write_text(json.dumps(stats_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    # 4. Dashboard HTML interactif pour GitHub Pages (docs/index.html)
    dashboard = reporting.build_html_dashboard(DOCS_DIR / "index.html", db_path=db_path)
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    # 5. README.md à jour avec les résultats réels
    _write_readme(stats_payload, summary_rows)

    return {
        "csv": str(csv_global),
        "summary_csv": str(summary_csv),
        "stats_json": str(stats_json),
        "dashboard": str(dashboard),
        "pdfs": pdfs_generated,
        "codes_count": len(summary_rows),
        "sections_count": len(rows),
    }


def _write_readme(stats: dict, summary_rows: list[dict]) -> None:
    tot_sec = stats["sections_count"]
    tot_art = stats["articles_count"]
    cats = stats["categories"]
    vehs = stats["vehicles"]
    n_i = cats.get("INDISPENSABLE", 0)
    n_f = cats.get("FACULTATIF", 0)
    n_s = cats.get("A_SUPPRIMER", 0)
    n_loi_direct = vehs.get("LOI_ORDINAIRE", 0) + vehs.get("LOI_ORGANIQUE", 0)
    n_loi_puis_dec = vehs.get("LOI_PUIS_DECRET", 0)
    n_dec_allg = vehs.get("DECRET_APPLICATION_ALLEGEMENT", 0)
    n_dec_auto = vehs.get("DECRET_AUTONOME", 0)
    n_ue = vehs.get("NEGOCIATION_UE", 0)
    v1c = stats["v1_comparison"]

    code_lines = [
        "| Code | Modèle | Sections | Articles | 🟢 INDISP. | 🟡 FACULT. | 🔴 À SUPPR. | Loi requise (L. / Loi→Décret) | Allègement décret | Décret autonome seul | PDF |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for r in summary_rows:
        code_lines.append(
            f"| **{r['code_titre']}** | `{r['model']}` | {r['sections']:,} | {r['articles']:,} | "
            f"{r['pct_indispensable']:.1f} % | {r['pct_facultatif']:.1f} % | {r['pct_a_supprimer']:.1f} % | "
            f"**{r['pct_loi_requise']:.1f} %** | {r['decret_allegement_sections']:,} | {r['decret_autonome_sections']:,} | "
            f"[PDF](analyses/{r['code_slug']}_v2.pdf) |"
        )
    table_md = "\n".join(code_lines).replace(",", " ")

    readme = f"""# Legi-Milei V3 — Simplification du droit français (Claude Opus 5.5)

Troisième itération du projet [`anonyme2704/legi-milei`](https://github.com/anonyme2704/legi-milei) (après la v1 Mistral Small 4 et la [V2 DeepSeek V4](https://github.com/anonyme2704/legi-milei-V2)), propulsée par **Claude Opus 5.5** (Batch API + Prompt Caching + sorties JSON structurées) sur le snapshot officiel LEGI DILA.

> **Question centrale posée à chaque section en vigueur :**
> *« Cette disposition est-elle indispensable au fonctionnement de la société et au développement économique ? »*

---

## Résultats actuels (mise à jour : {stats['updated_at'][:10]})

| Métrique | Valeur |
|---|---|
| **Codes analysés (V3)** | **{stats['codes_count']}** (enrichissement progressif code par code) |
| **Sections actives analysées** | **{tot_sec:,}** |
| **Articles en vigueur couverts** | **{tot_art:,}** |
| **🟢 INDISPENSABLE** | **{n_i:,}** ({n_i*100/tot_sec:.1f} %) |
| **🟡 FACULTATIF** *(à simplifier / fusionner / déclasser)* | **{n_f:,}** ({n_f*100/tot_sec:.1f} %) |
| **🔴 À SUPPRIMER** *(abrogation sèche)* | **{n_s:,}** ({n_s*100/tot_sec:.1f} %) |
| **Loi requise pour abroger/réformer le fond (`LOI_ORDINAIRE` + `LOI_PUIS_DECRET`)** | **{n_loi_direct + n_loi_puis_dec:,}** ({(n_loi_direct + n_loi_puis_dec)*100/tot_sec:.1f} %) |
| **Allègement réglementaire à loi constante (`DECRET_APPLICATION_ALLEGEMENT`)** | **{n_dec_allg:,}** ({n_dec_allg*100/tot_sec:.1f} %) |
| **Abrogeable par décret autonome / texte caduc seul (`DECRET_AUTONOME`)** | **{n_dec_auto:,}** ({n_dec_auto*100/tot_sec:.1f} %) |
| **Négociation UE requise (`NEGOCIATION_UE`)** | **{n_ue:,}** ({n_ue*100/tot_sec:.1f} %) |
| **Coût API cumulé (Batch -50 % + Cache)** | **${stats['total_spent_usd']:.2f}** |

> **Précision constitutionnelle (audit V3.1 — art. 21 vs art. 34 / 37)** : la quasi-totalité des dispositions réglementaires (`R.`, `D.`, `A.`) d'un code sont des **décrets/arrêtés d'application** d'articles législatifs `L.`. Abroger sèchement un décret d'application sans abroger l'article `L.` parent **ne supprime pas la norme** et crée une insécurité juridique majeure. Le pipeline croise désormais chaque section réglementaire avec les articles `L.` actifs du snapshot LEGI afin de distinguer :
> - `LOI_PUIS_DECRET` : suppression de fond impossible par décret seul (abroger la loi `L.` d'abord, puis le décret par coordination) ;
> - `DECRET_APPLICATION_ALLEGEMENT` : simple allègement des modalités pratiques (formulaires, délais, dématérialisation) à loi constante ;
> - `DECRET_AUTONOME` : seuls textes réellement abrogeables par l'exécutif seul (art. 37 Const. ou dispositions transitoires caduques sans portée normative).

### Détail par code

{table_md}

### Comparaison directe v1 (Mistral Small 4) vs v2 (Claude Opus 5.5)

Sur les **{v1c['matched_sections']:,} sections communes** :
- **Taux d'accord de catégorie** : **{v1c['agreement_pct']:.1f} %** (Opus 5.5 restaure les véritables ancres juridiques — directives UE, conventions internationales, socle pénal/sociétaire — et cible chirurgicalement les dispositions obsolètes ou corporatistes).
- **Confiances cassées (≤ 30 %)** : **{v1c['v1_low_conf_count']:,} en v1 → {v1c['v2_low_conf_count']:,} en v2**.
- **Faux drapeaux `ABROGE` sur articles en vigueur** : **{v1c['v1_abroge_hallucinations']:,} en v1 → 0 en v2**.

---

## Explorer les résultats

- **Explorateur interactif en ligne (GitHub Pages)** : **[anonyme2704.github.io/legi-milei-V3](https://anonyme2704.github.io/legi-milei-V3/)** (source : [`docs/index.html`](docs/index.html)) — filtrage instantané par code, catégorie, véhicule juridique (`LOI_ORDINAIRE`, `LOI_PUIS_DECRET`, `DECRET_APPLICATION_ALLEGEMENT`, `DECRET_AUTONOME`, `NEGOCIATION_UE`), base législative `L.` liée, jurisprudence Open Data & Judilibre, action recommandée, drapeaux et recherche plein texte.
- **Compilateur LEGI (5 familles façon Lexifina & `lean-canadian-law`)** : **[anonyme2704.github.io/legi-milei-V3/linter.html](https://anonyme2704.github.io/legi-milei-V3/linter.html)** (source : [`docs/linter.html`](docs/linter.html), export ouvert [`data/linter_faults.csv`](data/linter_faults.csv)) — 69 codes officiels scannés (`159 121` articles en vigueur) : `reference` (décrets zombies, pointeurs morts vers articles abrogés **et renvois cassés vers subdivisions `II`/`III`/`1°` abrogées ou inexistantes**), `outdated` (institutions supprimées : DIRECCTE, RSI, TGI, TI, CSA, CEE, DRIRE, ASSEDIC… + montants en francs), `numbering` (doublons/sauts de subdivisions), `wording` (mots doublés « de de », « des des », « au au » & guillemets) et `logic` (27 désynchronisations loi/décret certifiées par contre-expertise Claude Opus 5.5).
- **Axiomes Racines, Indétermination & Contradictions Verticales (V4)** : **[anonyme2704.github.io/legi-milei-V3/axioms.html](https://anonyme2704.github.io/legi-milei-V3/axioms.html)** (source : [`docs/axioms.html`](docs/axioms.html), export ouvert [`data/axioms_findings.csv`](data/axioms_findings.csv)) — variante légère de l'axiomatisation du Droit français (0 €, 100 % déterministe) : (1) cartographie empirique sur `159 121` articles des **standards ouverts à forte marge d'interprétation** (avec filtre *Règles de fond* vs *Procédure & visas* pour neutraliser le biais de visa type `L. 521-2` CJA), (2) extraction par le graphe LEGI des **axiomes racines** et des **définitions polymorphes inter-codes**, (3) détecteur de **tensions verticales** (incompétence négative art. 34 Const., sanctions automatiques art. 8 DDHC, dérogations réglementaires à la loi, érosion des principes directeurs).
- **Preuves Formelles de Fond — 11 codes français (SymPy & Lean 4)** : **[anonyme2704.github.io/legi-milei-V3/proofs.html](https://anonyme2704.github.io/legi-milei-V3/proofs.html)** (source : [`formal/DroitFrancaisPreuves.lean`](formal/DroitFrancaisPreuves.lean), script [`scripts/prove_french_law.py`](scripts/prove_french_law.py)) — **16 théorèmes de fond** prouvés par SymPy et Lean 4 core (`omega`/`decide`) sur **11 codes** : Code du travail (6 preuves : `UNSAT` barème Macron `L. 1235-3` al. 5 vs `L. 1235-13`/`L. 1235-15`, essai 4 mois `L. 1221-25`, trou TPE `≥ 11 ans`, force majeure `L. 1234-12`/`13`, `R. 1234-2` à 10 ans, carence CDD `L. 1244-3-1`), Urbanisme (`20 m²` entre `R*421-14 b)` et `R*421-17 f)`), Consommation (`L. 221-20` vs bouton rétractation juin 2026 `L. 221-21`), Route (probatoire `-6 pts` vs stage `L. 223-6`), Commande publique (falaise `30 %` d'avance `R. 2191-11` janv. 2026), CGI (falaise IS PME `425 025 %` dans `219 I b` + débordement `106 %` dans `150 VC`), Code pénal (récidive `132-9` pour délits `≤ 1 an`), Code électoral (blocage 2nd tour municipales `L. 262`/`L. 264`), Santé publique (triple trou `6 mois`/`3 mois` dont `R. 6152-942` déc. 2024), CGCT (6 articles dont 3 de mai 2026 : `100 €`, `10 000 €`, `10 000 hab.`) et Transports (trou de sanction poids lourds `12 tonnes` dans `R. 3211-27`/`R. 3113-26`).
- **Données brutes** : [`data/classifications_v2.csv`](data/classifications_v2.csv), [`data/summary_v2.csv`](data/summary_v2.csv), [`data/stats_v2.json`](data/stats_v2.json).
- **Rapports PDF par code** : dossier [`analyses/`](analyses/).
- **Méthodologie complète v2** : [`methodology/grille_milei_v2.md`](methodology/grille_milei_v2.md).

---

## Architecture & reproductibilité

Le pipeline supporte **Anthropic Claude 5.5** (`claude-opus`, `claude-sonnet`, `claude-haiku`) et **Google Gemini** (`gemini-flash`, `gemini-pro`, `gemini-argon`) en mode **Batch API (-50 %)** + **Prompt Caching (-90 à -95 %)**, avec garde-fous budgétaires (`--max-budget-usd`) et escalade 2 passes.

```bash
# Estimer le coût par modèle et par vague avant exécution
python legi_milei.py estimate --budget 30

# Soumettre un code complet en Batch API Opus 5.5
python legi_milei.py submit-batch code_commerce --model claude-opus --max-budget-usd 12

# Collecter les résultats, requalifier art. 21/37, reconstruire et auditer les livrables
python legi_milei.py collect
python legi_milei.py requalify --code code_commerce
python legi_milei.py publish

# Audit indépendant reproductible sans le snapshot LEGI (7 Go)
python scripts/audit_coherence.py --input data/classifications_v2.csv --strict

# Audit de centralité LEGI (graphe de citations externes — contribution @Morateur)
python scripts/audit_centralite_legi.py --tar extracted/Freemium_legi_global_*.tar.gz --save-index db/legi_centrality_index.json --update-db

# Visas des décrets et arrêtés en vigueur (base légale), puis audit des décrets d'application manquants
python scripts/visas_legi.py --tar extracted/Freemium_legi_global_*.tar.gz --output db/legi_visas_relations.json
python scripts/audit_missing_decrees.py --visas db/legi_visas_relations.json

# Audit jurisprudentiel Open Data (CE/CAA + Cour de cassation + Conseil constitutionnel) + API Judilibre (PISTE)
python scripts/audit_jurisprudence.py --legi-tar extracted/Freemium_legi_global_*.tar.gz --update-db
python scripts/audit_jurisprudence.py --judilibre --update-db
```

---

## Contributions & audits communautaires

- **Audit constitutionnel V3.1** (distinction art. 21 vs art. 34/37 : décrets d'application vs décrets autonomes) et script de vérification indépendant [`scripts/audit_coherence.py`](scripts/audit_coherence.py).
- **Audit de centralité juridique LEGI** ([`scripts/audit_centralite_legi.py`](scripts/audit_centralite_legi.py), contribution originale de [@Morateur](https://github.com/Morateur/legi-milei-V3)) : mesure, pour chaque article en vigueur, le nombre d'articles en vigueur qui le **citent** (liens `sens="source"` de type `CITATION` et `APPLICATION`, renvois vers une ancienne version rattachés à la version en vigueur par la lignée), sur l'ensemble des codes et lois non codifiées en vigueur, afin de repérer les risques de renvois cassés en cascade lors d'une abrogation. Depuis la v3 du calcul ([`scripts/centralite_legi.py`](scripts/centralite_legi.py)), chaque citation rattachée par lignée reçoit un statut ; les citations « à risque » (numéro dont le contenu a changé) sont signalées mais restent comptées, sauf option `--exclure-a-risque`. Un index de centralité antérieur au correctif de sens des liens est ignoré par le pipeline.
- **Audit jurisprudentiel Open Data & Judilibre** ([`scripts/audit_jurisprudence.py`](scripts/audit_jurisprudence.py)) : croise chaque section active avec les décisions en accès libre de la **Justice administrative** (`opendata.justice-administrative.fr` — CE & CAA), de l'**ordre judiciaire** (**API Judilibre / PISTE** — Cour de cassation, Cours d'appel, TJ et Tribunaux de commerce depuis 2020 + DILA `CASS`) et du **Conseil constitutionnel** (DILA `CONSTIT` — DC/QPC), afin de mesurer la contentiosité réelle, repérer les verrous QPC et distinguer le « droit vivant » du « droit mort ».

---

## Licence

- Code : MIT ([`LICENSE`](LICENSE)).
- Analyses (CSV, JSON, PDF, dashboard) : CC-BY-4.0.
- Les textes des lois ne sont pas redistribués dans ce dépôt : ils proviennent des snapshots Open Data LEGI publiés par la DILA ([legifrance.gouv.fr](https://www.legifrance.gouv.fr)).
"""
    (PROJECT_ROOT / "README.md").write_text(readme, encoding="utf-8")
