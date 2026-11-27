# Legi-Milei V3 — Simplification du droit français (Claude Opus 5.5)

Troisième itération du projet [`anonyme2704/legi-milei`](https://github.com/anonyme2704/legi-milei) (après la v1 Mistral Small 4 et la [V2 DeepSeek V4](https://github.com/anonyme2704/legi-milei-V2)), propulsée par **Claude Opus 5.5** (Batch API + Prompt Caching + sorties JSON structurées) sur le snapshot officiel LEGI DILA.

> **Question centrale posée à chaque section en vigueur :**
> *« Cette disposition est-elle indispensable au fonctionnement de la société et au développement économique ? »*

---

## Résultats actuels (mise à jour : 2026-11-27)

| Métrique | Valeur |
|---|---|
| **Codes analysés (v2)** | **1** (enrichissement progressif code par code) |
| **Sections actives analysées** | **1,270** |
| **Articles en vigueur couverts** | **7,231** |
| **🟢 INDISPENSABLE** | **118** (9.3 %) |
| **🟡 FACULTATIF** *(à simplifier / fusionner / déclasser)* | **1,004** (79.1 %) |
| **🔴 À SUPPRIMER** *(abrogation sèche)* | **148** (11.7 %) |
| **Modifiable par décret (sans vote du Parlement)** | **789** (62.1 %) |
| **Relevant de la Loi (art. 34 Const.)** | **359** (28.3 %) |
| **Coût API cumulé (Batch -50 % + Cache)** | **$10.23** |

### Détail par code

| Code | Modèle | Sections | Articles | 🟢 INDISP. | 🟡 FACULT. | 🔴 À SUPPR. | Modif. par décret | Rapport PDF |
|---|---|---:|---:|---:|---:|---:|---:|---|
| **Code de commerce** | `claude-opus-5-5` | 1 270 | 7 231 | 9.3 % | 79.1 % | 11.7 % | **62.1 %** | [PDF](analyses/code_commerce_v2.pdf) |

### Comparaison directe v1 (Mistral Small 4) vs v2 (Claude Opus 5.5)

Sur les **1,193 sections communes** :
- **Taux d'accord de catégorie** : **45.2 %** (Opus 5.5 restaure les véritables ancres juridiques — directives UE, conventions internationales, socle pénal/sociétaire — et cible chirurgicalement les dispositions obsolètes ou corporatistes).
- **Confiances cassées (≤ 30 %)** : **417 en v1 → 3 en v2**.
- **Faux drapeaux `ABROGE` sur articles en vigueur** : **213 en v1 → 0 en v2**.

---

## Explorer les résultats

- **Explorateur interactif en ligne (GitHub Pages)** : **[anonyme2704.github.io/legi-milei-V3](https://anonyme2704.github.io/legi-milei-V3/)** (source : [`docs/index.html`](docs/index.html)) — filtrage instantané par code, catégorie, véhicule juridique (`DECRET_SIMPLE`, `DECRET_CE`, `LOI_ORDINAIRE`, `NEGOCIATION_UE`), action recommandée, drapeaux (`SURTRANSPOSITION_UE`, `RENTE_CORPORATISTE`, `REGALIEN`, `UE`, `CONST`…), et recherche plein texte.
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

# Collecter les résultats et reconstruire data/, analyses/, docs/index.html et README.md
python legi_milei.py collect
python legi_milei.py publish
```

---

## Licence

- Code : MIT ([`LICENSE`](LICENSE)).
- Analyses (CSV, JSON, PDF, dashboard) : CC-BY-4.0.
- Les textes des lois ne sont pas redistribués dans ce dépôt : ils proviennent des snapshots Open Data LEGI publiés par la DILA ([legifrance.gouv.fr](https://www.legifrance.gouv.fr)).
