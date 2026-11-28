# Grille d'analyse juridique « Milei v2 » — Simplification du droit français

## Ce qui change par rapport à la v1

L'analyse des 42 243 décisions de la v1 (Mistral Small 4) a révélé quatre faiblesses structurelles corrigées dans cette v2 :

1. **Calibration de la confiance** : en v1, 36,6 % des sections avaient une confiance ≤ 30 (dont 6 561 à exactement `5`), signe d'une confusion entre l'échelle de confiance et l'échelle d'utilité. La v2 sépare explicitement **trois sous-scores objectifs (1–5)** de la **confiance épistémique (0–100)**.
2. **Drapeaux propres** : en v1, le drapeau `ABROGE` a été levé à tort sur 5 201 sections (12,3 %) alors que seuls des articles `VIGUEUR` étaient soumis. En v2, les « coquilles mortes » (sections sans article en vigueur) sont détectées **déterministement en Python (coût 0 $)**, et le drapeau `ABROGE` est retiré du prompt LLM.
3. **Actionnabilité juridique française (art. 34 & 37 de la Constitution)** : savoir qu'une section est superflue ne suffit pas — il faut savoir **par quel véhicule** la modifier ou l'abroger (`DECRET_SIMPLE` / `DECRET_CE` faisable demain par l'exécutif vs `LOI_ORDINAIRE` vs `NEGOCIATION_UE` vs `REVISION_CONSTITUTIONNELLE`).
4. **Ancrage textuel** : le modèle doit citer explicitement les numéros d'articles clés (`articles_cles`) qu'il a lus et utiliser une **architecture 2 passes** (Passe 1 rapide + Passe 2 d'arbitrage par un modèle frontier sur les cas sensibles, les ancres `INDISPENSABLE` ou les désaccords avec la v1).

---

## Cadre philosophique

**Question centrale** : *« Cette disposition est-elle indispensable au fonctionnement de la société et au développement économique ? »*

**Posture** : audacieuse (présomption de superfluité). La charge de la preuve incombe au maintien de la norme, pas à sa suppression. Aucune exception de principe pour les matières régaliennes : l'empilement bureaucratique existe aussi dans la défense, la justice ou la fiscalité.

---

## Les 3 catégories principales (compatibles v1)

| Catégorie | Définition |
|---|---|
| `INDISPENSABLE` | La société ou l'économie subirait un dommage **concret, grave et non substituable** en cas de suppression. Aucun mécanisme plus léger (responsabilité civile générale, contrat, assurance, auto-régulation) ne peut remplir la même fonction. |
| `FACULTATIF` | Le sujet traité est réel, mais le dispositif est **disproportionné, redondant, sur-précis ou substituable** par un mécanisme plus léger ou une règle de droit commun. |
| `A_SUPPRIMER` | Aucune valeur sociale ou économique nette résiduelle, voire destruction de valeur (bureaucratie pure, obsolescence, rente corporatiste, barrière à l'entrée, norme symbolique). |

## Dimensions enrichies (v2)

### 1. Action recommandée (`action_recommandee`)
- `CONSERVER` : maintenir en l'état (cohérent avec `INDISPENSABLE`).
- `SIMPLIFIER_REDACTION` : conserver le principe mais réduire drastiquement le volume, les renvois ou le formalisme procédural.
- `DECLASSER_REGLEMENTAIRE` : principe trop détaillé au niveau législatif (`L.`), à renvoyer au décret ou à un référentiel souple.
- `FUSIONNER_DROIT_COMMUN` : supprimer le régime spécial et absorber dans le droit commun (Code civil, droit commun des contrats, responsabilité civile, procédure générale).
- `ABROGER` : suppression sèche sans texte de remplacement.

### 2. Véhicule juridique requis (`vehicule_juridique` — distinction art. 21 vs art. 34 / 37)

> **Principe constitutionnel essentiel (correctif d'audit v3.1)** : dans les codes français, la quasi-totalité des articles `R.`, `D.` et `A.` sont des **règlements d'application** (art. 21 de la Constitution) pris pour exécuter un article législatif `L.`. Abroger sèchement un décret d'application sans abroger la loi parente **ne supprime pas la norme** : l'obligation légale demeure, et son absence de décret d'application crée une insécurité juridique majeure (et expose l'État à un recours devant le Conseil d'État).

- `AUCUN` : conserver en l'état (`action_recommandee = CONSERVER`).
- `LOI_ORDINAIRE` : articles `L.` relevant de l'art. 34 de la Constitution.
- `LOI_ORGANIQUE` : articles `LO.`.
- `LOI_PUIS_DECRET` : **articles `R.`/`D.`/`A.` pris en application d'un article `L.`** lorsque la suppression ou fusion sur le fond est visée → il faut **d'abord abroger ou modifier la loi parente**, puis abroger le décret d'application par coordination.
- `DECRET_APPLICATION_ALLEGEMENT` : **articles `R.`/`D.`/`A.` d'application d'une loi `L.`** lorsque seule une **simplification des modalités d'exécution** est visée (`SIMPLIFIER_REDACTION` : alléger les pièces, dématérialiser, raccourcir les délais) **à loi constante**, sans supprimer la norme législative elle-même.
- `DECRET_AUTONOME` : **règlement autonome (art. 37 Const.)** ou disposition réglementaire **sans aucune base législative active** (ex. texte transitoire expiré, renvoi mort sans portée normative, organisation administrative interne pure) — **seul cas véritablement abrogeable par l'exécutif seul sans créer d'incertitude légale**.
- `NEGOCIATION_UE` : transposition contrainte d'une directive ou exécution d'un règlement UE sans marge nationale.
- `REVISION_CONSTITUTIONNELLE` : principe à valeur constitutionnelle ou bloc de constitutionnalité.

### 3. Sous-scores analytiques (entiers 1 à 5)
- `necessite_ordre_public` : 1 (nul) → 5 (vital pour l'État de droit ou la sécurité physique)
- `fardeau_bureaucratique` : 1 (quasi nul) → 5 (très lourd : agréments préalables, commissions, délais, formalisme)
- `substituabilite` : 1 (aucun substitut privé/droit commun) → 5 (entièrement substituable par contrat, assurance ou droit commun)

### 4. Drapeaux normalisés (`drapeaux`)
- `REGALIEN` : défense, sécurité intérieure, justice, souveraineté, monnaie
- `UE` : transposition ou application directe du droit de l'Union européenne
- `SURTRANSPOSITION_UE` : règle française allant au-delà de l'exigence européenne minimale
- `CONST` : touche un droit, principe ou mécanisme à valeur constitutionnelle
- `PEN` : incrimination ou sanction pénale
- `FISC` : prélèvement obligatoire, assiette, recouvrement ou niche fiscale
- `OUTRE_MER` : régime d'adaptation ultramarine
- `DECRET_APPLICATION` : section réglementaire (`R.`/`D.`/`A.`) adossée à une base législative `L.` active (abrogation sèche impossible sans modifier d'abord la loi)
- `DECRET_AUTONOME_POSSIBLE` : section réglementaire sans base `L.` active (ou disposition transitoire caduque) réellement supprimable par décret/arrêté seul
- `RENTE_CORPORATISTE` : barrière à l'entrée ou monopole protégeant une profession/catégorie

---

## Règle de calibration de `confiance` (0–100)

La confiance mesure la **certitude analytique du classement**, **JAMAIS** l'utilité de la loi :
- **85–100** : cas limpide, critères sans ambiguïté (ex. homicide involontaire = `INDISPENSABLE` conf. 95 ; commission administrative obsolète = `A_SUPPRIMER` conf. 95).
- **65–84** : arbitrage solide mais comportant des nuances (ex. section hétérogène mêlant un article clé et 15 articles procéduraux).
- **40–64** : cas frontière ou section tronquée où un arbitrage humain ou de Passe 2 (modèle frontier) est recommandé.
- **0–39** : contexte insuffisant (renvois massifs vers d'autres articles absents du texte fourni).
