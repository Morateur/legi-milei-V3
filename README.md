# Legi-Milei V3 — Simplification du droit français (Claude Opus 5.5)

Troisième itération du projet [`anonyme2704/legi-milei`](https://github.com/anonyme2704/legi-milei) (après la v1 Mistral Small 4 et la [V2 DeepSeek V4](https://github.com/anonyme2704/legi-milei-V2)), propulsée par **Claude Opus 5.5** (Batch API + Prompt Caching + sorties JSON structurées) sur le snapshot officiel LEGI DILA.

> **Question centrale posée à chaque section en vigueur :**
> *« Cette disposition est-elle indispensable au fonctionnement de la société et au développement économique ? »*

---

## Résultats actuels (mise à jour : 2026-12-09)

| Métrique | Valeur |
|---|---|
| **Codes analysés (V3)** | **8** (enrichissement progressif code par code) |
| **Sections actives analysées** | **7,201** |
| **Articles en vigueur couverts** | **27,814** |
| **🟢 INDISPENSABLE** | **1,166** (16.2 %) |
| **🟡 FACULTATIF** *(à simplifier / fusionner / déclasser)* | **4,966** (69.0 %) |
| **🔴 À SUPPRIMER** *(abrogation sèche)* | **1,069** (14.8 %) |
| **Loi requise pour abroger/réformer le fond (`LOI_ORDINAIRE` + `LOI_PUIS_DECRET`)** | **3,462** (48.1 %) |
| **Allègement réglementaire à loi constante (`DECRET_APPLICATION_ALLEGEMENT`)** | **2,430** (33.7 %) |
| **Abrogeable par décret autonome / texte caduc seul (`DECRET_AUTONOME`)** | **113** (1.6 %) |
| **Négociation UE requise (`NEGOCIATION_UE`)** | **30** (0.4 %) |
| **Coût API cumulé (Batch -50 % + Cache)** | **$71.25** |

> **Précision constitutionnelle (audit V3.1 — art. 21 vs art. 34 / 37)** : la quasi-totalité des dispositions réglementaires (`R.`, `D.`, `A.`) d'un code sont des **décrets/arrêtés d'application** d'articles législatifs `L.`. Abroger sèchement un décret d'application sans abroger l'article `L.` parent **ne supprime pas la norme** et crée une insécurité juridique majeure. Le pipeline croise désormais chaque section réglementaire avec les articles `L.` actifs du snapshot LEGI afin de distinguer :
> - `LOI_PUIS_DECRET` : suppression de fond impossible par décret seul (abroger la loi `L.` d'abord, puis le décret par coordination) ;
> - `DECRET_APPLICATION_ALLEGEMENT` : simple allègement des modalités pratiques (formulaires, délais, dématérialisation) à loi constante ;
> - `DECRET_AUTONOME` : seuls textes réellement abrogeables par l'exécutif seul (art. 37 Const. ou dispositions transitoires caduques sans portée normative).

### Détail par code

| Code | Modèle | Sections | Articles | 🟢 INDISP. | 🟡 FACULT. | 🔴 À SUPPR. | Loi requise (L. / Loi→Décret) | Allègement décret | Décret autonome seul | PDF |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **Code de l'environnement** | `mistral-large-4` | 1 845 | 7 201 | 21.5 % | 64.4 % | 14.1 % | **36.0 %** | 738 | 43 | [PDF](analyses/code_environnement_v2.pdf) |
| **Code de commerce** | `claude-opus-5-5` | 1 270 | 7 231 | 9.3 % | 82.8 % | 7.9 % | **39.9 %** | 639 | 3 | [PDF](analyses/code_commerce_v2.pdf) |
| **Code de la construction et de l'habitation** | `mistral-large-4` | 889 | 4 054 | 8.0 % | 69.7 % | 22.3 % | **48.8 %** | 361 | 23 | [PDF](analyses/code_construction_v2.pdf) |
| **Code de la commande publique** | `mistral-large-4` | 778 | 1 789 | 27.1 % | 63.4 % | 9.5 % | **40.4 %** | 214 | 35 | [PDF](analyses/code_commande_publique_v2.pdf) |
| **Code général des impôts** | `mistral-large-4` | 727 | 1 966 | 16.1 % | 63.1 % | 20.8 % | **83.1 %** | 0 | 0 | [PDF](analyses/code_impots_v2.pdf) |
| **Code de l'urbanisme** | `mistral-large-4` | 676 | 2 367 | 11.4 % | 75.7 % | 12.9 % | **49.0 %** | 260 | 6 | [PDF](analyses/code_urbanisme_v2.pdf) |
| **Code de la consommation** | `mistral-large-4` | 571 | 1 911 | 24.9 % | 62.4 % | 12.8 % | **53.6 %** | 117 | 2 | [PDF](analyses/code_consommation_v2.pdf) |
| **Code des impositions sur les biens et services** | `claude-sonnet-5-5` | 445 | 1 295 | 7.4 % | 64.3 % | 28.3 % | **67.9 %** | 101 | 1 | [PDF](analyses/code_impositions_biens_services_v2.pdf) |

### Comparaison directe v1 (Mistral Small 4) vs v2 (Claude Opus 5.5)

Sur les **6,402 sections communes** :
- **Taux d'accord de catégorie** : **38.9 %** (Opus 5.5 restaure les véritables ancres juridiques — directives UE, conventions internationales, socle pénal/sociétaire — et cible chirurgicalement les dispositions obsolètes ou corporatistes).
- **Confiances cassées (≤ 30 %)** : **2,532 en v1 → 5 en v2**.
- **Faux drapeaux `ABROGE` sur articles en vigueur** : **903 en v1 → 0 en v2**.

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
