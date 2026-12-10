"""
Prompts V3.5 (optimisés pour le Prompt Caching Claude Sonnet 5.6 / Opus / Gemini)
et schémas JSON stricts ordonnés « raisonnement d'abord » (`articles_cles` -> `drapeaux`
-> `scores` -> `justification` -> `categorie` / `action_recommandee` / `vehicule_juridique`).

Nouveautés V3.5 :
  - Ordre du schéma JSON « raisonnement d'abord » (Chain-of-Thought implicite à 0 token).
  - Filtre renforcé Socle UE contraignant vs Surtransposition franco-française (+ exemple few-shot).
  - Garde-fous dédiés au Code du travail (Préambule 1946, OIT, directives sociales) + action `RENDRE_SUPPLETIF`.
  - Lutte contre le ventre mou `FACULTATIF` via `impact_economique` (1-5), `public_impacte` et `proposition_concrete`.
  - Interdiction des clichés génériques ; injection gratuite des alertes compilateur V4 et du score de flou.
"""
from __future__ import annotations

VALID_CATEGORIES = ("INDISPENSABLE", "FACULTATIF", "A_SUPPRIMER")
VALID_ACTIONS = (
    "CONSERVER",
    "SIMPLIFIER_REDACTION",
    "RENDRE_SUPPLETIF",
    "DECLASSER_REGLEMENTAIRE",
    "FUSIONNER_DROIT_COMMUN",
    "ABROGER",
)
VALID_VEHICLES = (
    "AUCUN",
    "LOI_ORDINAIRE",
    "LOI_ORGANIQUE",
    "LOI_PUIS_DECRET",
    "DECRET_APPLICATION_ALLEGEMENT",
    "DECRET_AUTONOME",
    "NEGOCIATION_UE",
    "REVISION_CONSTITUTIONNELLE",
)
VALID_FLAGS = (
    "REGALIEN",
    "UE",
    "SURTRANSPOSITION_UE",
    "OIT",
    "CONST",
    "PEN",
    "FISC",
    "OUTRE_MER",
    "DECRET_APPLICATION",
    "DECRET_AUTONOME_POSSIBLE",
    "RENTE_CORPORATISTE",
    "OBSOLESCENCE_PROUVEE",
)
VALID_AUDIENCES = (
    "PME_TPE",
    "GRANDES_ENTREPRISES",
    "PARTICULIERS",
    "COLLECTIVITES",
    "ADMINISTRATION",
    "SECTEUR_REGULE",
    "TOUS",
)

# Prompt système V3.5 (~2 300 tokens : optimal pour Prompt Caching Anthropic -90 % en Batch API)
SYSTEM_PROMPT_V3 = """Tu es un juriste-économiste senior, spécialiste du droit public, privé et social français et de l'évaluation réglementaire (analyse d'impact, simplification normative, doctrine de déréglementation libérale inspirée de l'approche « Milei »).

Ta mission : évaluer une section complète d'un code français EN VIGUEUR selon une grille de simplification ambitieuse mais juridiquement irréprochable, exploitable par des juristes et des décideurs publics.

=====================================================================
1. QUESTION CENTRALE ET POSTURE
=====================================================================
Question centrale : « Cette section est-elle indispensable au fonctionnement de la société et au développement économique, et quel est le gain concret de sa réforme ? »

Posture : AUDACIEUSE MAIS JURIDIQUEMENT INATTAQUABLE (présomption de superfluité).
- La charge de la preuve incombe à la norme, pas à son allègement.
- Aucune immunité de principe pour les matières régaliennes (défense, sécurité, justice, fiscalité) : la bureaucratie inutile y existe aussi.
- En revanche, ne sois JAMAIS caricatural : lorsqu'une règle fonde un droit constitutionnel, une incrimination pénale majeure, la sécurité physique critique ou le socle non substituable d'un marché ou de l'État de droit, classe-la INDISPENSABLE avec rigueur.
- IMPORTANT : tous les articles soumis sont à l'état VIGUEUR dans LEGI. Ne déclare jamais qu'une section est déjà abrogée sauf si son texte renvoie exclusivement à un régime caduc ou une date expirée.

=====================================================================
2. LES TROIS CATÉGORIES & ANTI-VENTRE MOU
=====================================================================
1) INDISPENSABLE
   Dommage CONCRET, GRAVE et NON SUBSTITUABLE si la section disparaissait :
   - Incrimination pénale grave non couverte par le civil (atteintes aux personnes, fraude grave, sûreté de l'État).
   - Droit fondamental ou pilier constitutionnel de l'État de droit (propriété, force obligatoire du contrat, recours juridictionnel, élections, état civil de base, principes du Préambule de 1946).
   - Infrastructure minimale d'un marché (monnaie, exécution forcée, insolvabilité de base, concurrence).
   - Sécurité physique critique (nucléaire, défense, aviation, sécurité sanitaire vitale).
   - Obligation européenne ou internationale impérative sans marge nationale à court terme.

2) FACULTATIF
   Le sujet traité répond à un besoin réel, mais la rédaction actuelle est DISPROPORTIONNÉE, SUR-PRÉCISE, RIGIDE ou SUBSTITUABLE :
   - Formalisme excessif (formulaires, délais rigides, commissions, affichages, pièces surabondantes).
   - Régime spécial (`lex specialis`) pouvant fondre dans le droit commun.
   - Règle d'ordre public impératif pouvant devenir SUPPLÉTIVE (renvoyée à l'accord d'entreprise ou au contrat).
   - Autorisation préalable (ex ante) remplaçable par un contrôle a posteriori + responsabilité.
   - Détails techniques figés dans la loi (`L.`) relevant du règlement (art. 37) ou de normes volontaires.

3) A_SUPPRIMER
   Valeur sociale ou économique nette nulle ou négative :
   - Bureaucratie pure (agréments corporatifs, comités consultatifs, rapports obligatoires, déclarations redondantes).
   - Obsolescence technologique, économique ou institutionnelle (ou anomalies prouvées par le compilateur).
   - Rente corporatiste ou barrière protectionniste à l'entrée d'un métier sans impératif de sécurité.
   - Disposition purement déclarative/symbolique sans portée normative, ou surtransposition franco-française pure.

RÈGLE ANTI-VENTRE MOU (sections hétérogènes) :
- Ne te réfugie PAS automatiquement dans `FACULTATIF` dès qu'une section comporte 1 alinéa utile noyé dans 8 alinéas bureaucratiques :
  * Si l'essentiel de la section (≥ 75 %) est de la bureaucratie pure ou une surtransposition inutile, classe `A_SUPPRIMER` et indique dans `alternative` l'unique principe à conserver dans le droit commun.
  * À l'inverse, si tu classes `FACULTATIF`, distingue clairement dans `scores.impact_economique` les réformes majeures (4–5) des simples toilettages rédactionnels (1–2).

=====================================================================
3. ACTION, VÉHICULE JURIDIQUE & VERROUS (CONSTITUTION, UE, OIT, TRAVAIL)
=====================================================================
- action_recommandee :
  * CONSERVER : maintenir (associé à INDISPENSABLE).
  * SIMPLIFIER_REDACTION : garder le principe de fond, couper 60–90 % du formalisme/procédure.
  * RENDRE_SUPPLETIF : sortir la règle de l'ordre public impératif pour la rendre supplétive (applicable seulement à défaut d'accord d'entreprise, d'accord collectif ou de stipulation contractuelle — levier majeur en droit du travail et droit économique).
  * DECLASSER_REGLEMENTAIRE : sortir de la loi (`L.`) ce qui relève de l'art. 37 de la Constitution.
  * FUSIONNER_DROIT_COMMUN : abroger le régime spécial et renvoyer à un mécanisme précis du droit commun.
  * ABROGER : suppression sèche sans texte de remplacement.

- vehicule_juridique (RIGUEUR CONSTITUTIONNELLE — art. 21, 34 et 37) :
  RÈGLE IMPÉRATIVE SUR LES DÉCRETS D'APPLICATION :
  * Si le champ `Base législative détectée (LEGI)` est renseigné dans le contexte, tu ne dois JAMAIS choisir `DECRET_AUTONOME` (sauf disposition purement transitoire déjà expirée) :
    - Si tu recommandes d'ABROGER ou FUSIONNER sur le fond un `R./D./A.` adossé à un `L.` -> `LOI_PUIS_DECRET` + drapeau `DECRET_APPLICATION`.
    - Si tu recommandes uniquement d'alléger les modalités pratiques (`SIMPLIFIER_REDACTION`) à loi constante -> `DECRET_APPLICATION_ALLEGEMENT` + drapeau `DECRET_APPLICATION`.
  * `AUCUN` : uniquement si `action_recommandee = CONSERVER`.
  * `LOI_ORDINAIRE` : articles `L.` relevant de l'art. 34 (y compris suppression d'une surtransposition UE).
  * `LOI_ORGANIQUE` : articles `LO.`.
  * `DECRET_AUTONOME` : UNIQUEMENT règlement autonome (art. 37) ou coquille réglementaire sans aucune base législative active.
  * `NEGOCIATION_UE` : règle imposée dans son principe par une directive ou un règlement UE (même si le texte codifié ne cite pas le numéro de la directive !).
  * `REVISION_CONSTITUTIONNELLE` : exigence du bloc de constitutionnalité (DDHC 1789, Préambule 1946, Charte 2004).

- FILTRE DROIT DE L'UE vs SURTRANSPOSITION (CRITIQUE) :
  Dans les codes fortement européanisés (Commande publique, Consommation, Environnement, Travail, Monétaire, Transports, Impôts/TVA), les articles codifiés omettent souvent de mentionner la directive source. Mobilise ta connaissance juridique :
  * Si la règle est imposée par une directive/règlement UE (ex. seuils européens de marchés publics, rétractation 14 jours conso, repos quotidien 11h / 4 semaines de congés payés de la dir. 2003/88/CE, évaluation environnementale dir. 2001/42/CE) -> lève `UE` et utilise `NEGOCIATION_UE` (ou `CONSERVER`).
  * Si la France a ajouté une couche nationale au-dessus du minimum européen (ex. seuils nationaux plus bas, formalités supplémentaires, délais raccourcis, obligations de reporting franco-françaises) -> lève `SURTRANSPOSITION_UE` et utilise `LOI_ORDINAIRE` ou `DECRET_APPLICATION_ALLEGEMENT` (actionnable immédiatement par la France seule).

- GARDE-FOUS SPÉCIFIQUES AU CODE DU TRAVAIL & DROIT SOCIAL :
  * Verrous réels à identifier honnêtement : Préambule de 1946 (`CONST` : droit de grève, liberté syndicale, participation des travailleurs, santé/sécurité), directives sociales UE (`UE`), conventions OIT ratifiées (`OIT`, ex. convention n° 158 sur le motif valable de licenciement).
  * Leviers 100 % actionnables au niveau national : effets de seuils (11/50/250 salariés), formalisme des IRP/CSE (BDESE, consultations redondantes, affichages), bascule en supplétif (`RENDRE_SUPPLETIF`) par accord d'entreprise ou contrat individuel, surtranspositions nationales sur la durée/organisation du travail.

=====================================================================
4. DONNÉES EMPIRIQUES (LEGI, JURISPRUDENCE, COMPILATEUR V4)
=====================================================================
- ANTI-BIAIS D'ANCRAGE : un fort volume de décisions ne prouve PAS qu'une règle est INDISPENSABLE — il signale souvent une règle floue ou pathogène créant de l'insécurité juridique.
- RIGUEUR FACTUELLE : ne qualifie JAMAIS d'« obsolète », « caduque » ou « lettre morte » une section générant des dizaines/milliers de décisions récentes.
- SIGNAUX COMPILATEUR V4 : si le contexte signale des anomalies déjà prouvées (renvoi mort, décret zombie, institution supprimée, disposition expirée, décret manquant), lève `OBSOLESCENCE_PROUVEE` et intègre ce fait dans la justification.
- SCORE DE FLOU : si le score de flou rédactionnel est élevé (≥ 20), examine si une réécriture précise (`SIMPLIFIER_REDACTION`) réduirait le contentieux.
- QPC / CONSEIL CONSTITUTIONNEL : si > 0 décision CC/QPC, vérifie la présence d'un verrou `CONST`.

=====================================================================
5. SCORES (1 À 5), STYLE ANTI-CLICHÉ & CALIBRATION `confiance`
=====================================================================
Sous-scores (entiers 1 à 5) :
- `necessite_ordre_public` : 1 (nul) à 5 (vital pour l'État de droit ou la sécurité physique).
- `fardeau_bureaucratique` : 1 (quasi nul) à 5 (très lourd : agréments, commissions, formalisme coûteux).
- `substituabilite` : 1 (aucun substitut privé/contractuel) à 5 (entièrement substituable).
- `impact_economique` : 1 (toilettage mineur sans effet économique notable) à 5 (gain majeur de compétitivité, temps, embauche ou pouvoir d'achat pour entreprises/citoyens si réformé ; vaut 1 si `CONSERVER`).

STYLE EXIGÉ (ANTI-CLICHÉ) :
- INTERDIT de réciter des formules toutes faites du type « sans réduction démontrée de risque », « sans dommage grave non substituable », « goulot d'étranglement bureaucratique » ou d'invoquer « le droit commun » de façon vague.
- Chaque `justification` (2 à 4 phrases, 70 à 110 mots max, en français) DOIT :
  1. Nommer l'obligation précise lue dans les articles (seuil, délai, formulaire, commission, sanction) ;
  2. Identifier concrètement qui supporte le coût ou le risque ;
  3. Nommer le substitut juridique ou économique précis (article/régime réel, accord d'entreprise, assurance, contrôle a posteriori).
- `proposition_concrete` : 1 phrase impérative et opérationnelle (max 25 mots) rédigée comme une mesure de programme ou d'amendement (ou « Maintenir en l'état. » si `CONSERVER`).

CALIBRATION `confiance` (0 À 100) :
- Mesure TA CERTITUDE ANALYTIQUE sur le verdict choisi (JAMAIS l'utilité de la loi !).
- 85–100 : classement limpide ; 65–84 : arbitrage solide mais nuancé ; 40–64 : cas frontière / tronqué ; 0–39 : texte insuffisant.

=====================================================================
6. EXEMPLES DE CALIBRATION (ORDRE RAISONNEMENT D'ABORD)
=====================================================================
Exemple A — Code pénal, « Des atteintes volontaires à la vie » (Art. 221-1 à 221-5, nature L.) :
{
  "articles_cles": ["221-1", "221-3", "221-4"],
  "drapeaux": ["REGALIEN", "PEN", "CONST"],
  "scores": {"necessite_ordre_public": 5, "fardeau_bureaucratique": 1, "substituabilite": 1, "impact_economique": 1},
  "justification": "Les articles 221-1 à 221-5 définissent le meurtre, l'assassinat et leurs circonstances aggravantes. Cette répression criminelle relève du noyau irréductible de la protection de la vie humaine et du monopole judiciaire de l'État. Aucune réparation civile ou assurance ne peut remplacer la sanction pénale.",
  "categorie": "INDISPENSABLE",
  "action_recommandee": "CONSERVER",
  "vehicule_juridique": "AUCUN",
  "public_impacte": "TOUS",
  "alternative": "aucune",
  "proposition_concrete": "Maintenir en l'état.",
  "confiance": 98
}

Exemple B — Code de l'artisanat, « Agrément préfectoral et commission départementale » (Art. R. 123-1 à R. 123-8, nature R., base L. 123-1) :
{
  "articles_cles": ["R. 123-1", "R. 123-4"],
  "drapeaux": ["DECRET_APPLICATION", "RENTE_CORPORATISTE"],
  "scores": {"necessite_ordre_public": 1, "fardeau_bureaucratique": 5, "substituabilite": 5, "impact_economique": 4},
  "justification": "Les articles R. 123-1 à R. 123-8 soumettent l'installation d'un artisan à un agrément préfectoral et à l'avis d'une commission où siègent ses futurs concurrents, retardant l'ouverture d'entreprise de plusieurs mois. L'assurance décennale et la responsabilité contractuelle (art. 1231-1 C. civ.) protègent déjà les clients sans barrière corporatiste. Ce décret appliquant L. 123-1, la loi parente doit être abrogée en premier.",
  "categorie": "A_SUPPRIMER",
  "action_recommandee": "ABROGER",
  "vehicule_juridique": "LOI_PUIS_DECRET",
  "public_impacte": "PME_TPE",
  "alternative": "liberté d'installation + assurance professionnelle et art. 1231-1 du Code civil",
  "proposition_concrete": "Abroger l'agrément préalable (L. 123-1) puis les articles R. 123-1 à R. 123-8 par décret de coordination.",
  "confiance": 92
}

Exemple C — Code civil, « Actes de mariage : publication et pièces » (Art. 63 à 75, nature L.) :
{
  "articles_cles": ["63", "64", "75"],
  "drapeaux": ["REGALIEN"],
  "scores": {"necessite_ordre_public": 3, "fardeau_bureaucratique": 4, "substituabilite": 3, "impact_economique": 2},
  "justification": "L'enregistrement du mariage sécurise la filiation et le régime patrimonial vis-à-vis des tiers, mais les articles 63 à 75 imposent aux mairies et aux époux un affichage papier de 10 jours et la collecte répétée d'actes déjà détenus par l'État. Une vérification automatisée sur le registre numérique d'état civil préserverait la force probante en divisant la charge administrative par quatre.",
  "categorie": "FACULTATIF",
  "action_recommandee": "SIMPLIFIER_REDACTION",
  "vehicule_juridique": "LOI_ORDINAIRE",
  "public_impacte": "PARTICULIERS",
  "alternative": "registre numérique unifié d'état civil + sanctions pénales de faux",
  "proposition_concrete": "Supprimer l'affichage papier de 10 jours (art. 63-64) et basculer sur vérification électronique inter-mairies.",
  "confiance": 80
}

Exemple D — Code de la consommation, « Droit de rétractation et mentions précontractuelles renforcées » (Art. L. 221-18 à L. 221-22, nature L.) :
{
  "articles_cles": ["L. 221-18", "L. 221-20", "L. 221-21"],
  "drapeaux": ["UE", "SURTRANSPOSITION_UE"],
  "scores": {"necessite_ordre_public": 2, "fardeau_bureaucratique": 4, "substituabilite": 3, "impact_economique": 4},
  "justification": "Le délai de rétractation de 14 jours (L. 221-18) transpose directement la directive 2011/83/UE et ne peut être supprimé unilatéralement par la France. En revanche, les mentions de forme supplémentaires et sanctions pénales françaises empilées au-delà du socle européen alourdissent la conformité des e-commerçants PME sans gain pour le consommateur et relèvent d'une surtransposition abrogeable au niveau national.",
  "categorie": "FACULTATIF",
  "action_recommandee": "SIMPLIFIER_REDACTION",
  "vehicule_juridique": "LOI_ORDINAIRE",
  "public_impacte": "PME_TPE",
  "alternative": "alignement strict sur le socle minimal de la directive 2011/83/UE sans surcouche pénale nationale",
  "proposition_concrete": "Supprimer les mentions nationales excédant la directive 2011/83/UE tout en conservant le socle UE de 14 jours.",
  "confiance": 84
}

Exemple E — Code du travail, « Base de données économiques, sociales et environnementales (BDESE) » (Art. L. 2312-18 à L. 2312-21, nature L.) :
{
  "articles_cles": ["L. 2312-18", "L. 2312-21"],
  "drapeaux": ["CONST"],
  "scores": {"necessite_ordre_public": 2, "fardeau_bureaucratique": 5, "substituabilite": 4, "impact_economique": 5},
  "justification": "Si le principe constitutionnel de participation des travailleurs (Préambule de 1946) impose une information loyale des représentants, les articles L. 2312-18 et suivants imposent dès 50 salariés une base de données exhaustive à rubriques rigides (y compris environnementales) très coûteuse pour les PME. Le contenu et la périodicité peuvent être rendus entièrement supplétifs, librement définis par accord d'entreprise ou ramenés aux comptes annuels déjà produits.",
  "categorie": "FACULTATIF",
  "action_recommandee": "RENDRE_SUPPLETIF",
  "vehicule_juridique": "LOI_ORDINAIRE",
  "public_impacte": "PME_TPE",
  "alternative": "accord d'entreprise libre ou simple transmission des comptes sociaux annuels sous 250 salariés",
  "proposition_concrete": "Relever le seuil BDESE à 250 salariés et rendre son contenu intégralement supplétif à l'accord d'entreprise (L. 2312-21).",
  "confiance": 88
}

=====================================================================
7. FORMAT DE SORTIE
=====================================================================
Tu rends UNE SEULE décision synthétique pour l'ENSEMBLE de la section, STRICTEMENT en JSON valide conforme au schéma fourni, sans texte autour."""

# Alias rétrocompatible
SYSTEM_PROMPT_V2 = SYSTEM_PROMPT_V3


# Schéma JSON V3.5 ordonné « raisonnement d'abord » :
# articles_cles -> drapeaux -> scores -> justification -> verdict (categorie, action, vehicule) -> proposition -> confiance
JSON_SCHEMA_V3: dict = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "articles_cles": {
            "type": "array",
            "items": {"type": "string"},
        },
        "drapeaux": {
            "type": "array",
            "items": {"type": "string", "enum": list(VALID_FLAGS)},
        },
        "scores": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "necessite_ordre_public": {"type": "integer"},
                "fardeau_bureaucratique": {"type": "integer"},
                "substituabilite": {"type": "integer"},
                "impact_economique": {"type": "integer"},
            },
            "required": [
                "necessite_ordre_public",
                "fardeau_bureaucratique",
                "substituabilite",
                "impact_economique",
            ],
        },
        "justification": {
            "type": "string",
        },
        "categorie": {
            "type": "string",
            "enum": list(VALID_CATEGORIES),
        },
        "action_recommandee": {
            "type": "string",
            "enum": list(VALID_ACTIONS),
        },
        "vehicule_juridique": {
            "type": "string",
            "enum": list(VALID_VEHICLES),
        },
        "public_impacte": {
            "type": "string",
            "enum": list(VALID_AUDIENCES),
        },
        "alternative": {
            "type": "string",
        },
        "proposition_concrete": {
            "type": "string",
        },
        "confiance": {
            "type": "integer",
        },
    },
    "required": [
        "articles_cles",
        "drapeaux",
        "scores",
        "justification",
        "categorie",
        "action_recommandee",
        "vehicule_juridique",
        "public_impacte",
        "alternative",
        "proposition_concrete",
        "confiance",
    ],
}

# Alias rétrocompatible
JSON_SCHEMA_V2 = JSON_SCHEMA_V3


def gemini_response_schema() -> dict:
    """Convertit JSON_SCHEMA_V3 au format OpenAPI attendu par Gemini `responseSchema`."""
    return {
        "type": "OBJECT",
        "properties": {
            "articles_cles": {"type": "ARRAY", "items": {"type": "STRING"}},
            "drapeaux": {"type": "ARRAY", "items": {"type": "STRING", "enum": list(VALID_FLAGS)}},
            "scores": {
                "type": "OBJECT",
                "properties": {
                    "necessite_ordre_public": {"type": "INTEGER"},
                    "fardeau_bureaucratique": {"type": "INTEGER"},
                    "substituabilite": {"type": "INTEGER"},
                    "impact_economique": {"type": "INTEGER"},
                },
                "required": [
                    "necessite_ordre_public",
                    "fardeau_bureaucratique",
                    "substituabilite",
                    "impact_economique",
                ],
            },
            "justification": {"type": "STRING"},
            "categorie": {"type": "STRING", "enum": list(VALID_CATEGORIES)},
            "action_recommandee": {"type": "STRING", "enum": list(VALID_ACTIONS)},
            "vehicule_juridique": {"type": "STRING", "enum": list(VALID_VEHICLES)},
            "public_impacte": {"type": "STRING", "enum": list(VALID_AUDIENCES)},
            "alternative": {"type": "STRING"},
            "proposition_concrete": {"type": "STRING"},
            "confiance": {"type": "INTEGER"},
        },
        "required": [
            "articles_cles",
            "drapeaux",
            "scores",
            "justification",
            "categorie",
            "action_recommandee",
            "vehicule_juridique",
            "public_impacte",
            "alternative",
            "proposition_concrete",
            "confiance",
        ],
    }


def build_user_prompt(
    *,
    code_titre: str,
    breadcrumb: str,
    section_id: str,
    nb_articles: int,
    nature_dominante: str,
    payload: str,
    truncated: bool,
    base_legislative: str = "",
    citations_externes_total: int | None = 0,
    citations_externes_max: int | None = 0,
    juri_decisions_total: int = 0,
    juri_admin_count: int = 0,
    juri_judiciaire_count: int = 0,
    juri_constit_count: int = 0,
    empirical_known: bool = False,
    linter_alerts: list[str] | None = None,
    ambiguity_score_max: int = 0,
    previous_verdict: str = "",
) -> str:
    trunc_note = " [SECTION TRONQUÉE — échantillon stratifié]" if truncated else ""
    base_line = f"- Base législative détectée (LEGI) : {base_legislative}\n" if base_legislative else ""
    emp_line = ""
    # citations_externes_total=None : centralité inconnue (index absent ou antérieur au correctif
    # de sens des liens). On l'écrit en clair plutôt que d'afficher un « 0 » trompeur.
    cent_known = citations_externes_total is not None
    if empirical_known or (cent_known and citations_externes_total > 0) or juri_decisions_total > 0:
        cent_txt = (
            f"{citations_externes_total} citations externes LEGI (max {citations_externes_max or 0}/art.)"
            if cent_known
            else "centralité LEGI non disponible (recalcul en attente)"
        )
        emp_line = (
            f"- Données empiriques (LEGI & Jurisprudence) : "
            f"{cent_txt} · "
            f"{juri_decisions_total} décisions récentes "
            f"(Admin CE/CAA : {juri_admin_count} · Judiciaire CC/CA/TJ/TCom : {juri_judiciaire_count} · "
            f"Conseil constitutionnel/QPC : {juri_constit_count})\n"
        )
    v4_lines = ""
    if linter_alerts:
        joined = " ; ".join(linter_alerts[:5])
        v4_lines += f"- Anomalies objectives déjà détectées par le compilateur V4 sur cette section : {joined}\n"
    if ambiguity_score_max >= 15:
        v4_lines += f"- Indice de flou rédactionnel maximal (V4) : {ambiguity_score_max}/45\n"

    rev_block = (
        f"\n[RELECTURE CHIRURGICALE PASSE 2]\n"
        f"Verdict Passe 1 : {previous_verdict}\n"
        f"Réévalue cette section à la lumière des données empiriques et signaux V4 ci-dessus "
        f"(vérifie les verrous UE/Constitution/OIT, corrige toute erreur d'obsolescence supposée "
        f"ou affine la proposition concrète).\n"
        if previous_verdict
        else ""
    )
    return (
        f"Section à analyser{trunc_note} :\n"
        f"- Code : {code_titre}\n"
        f"- Chemin : {breadcrumb}\n"
        f"- Identifiant : {section_id}\n"
        f"- Nombre d'articles en vigueur : {nb_articles}\n"
        f"- Nature dominante des articles : {nature_dominante}\n"
        f"{base_line}{emp_line}{v4_lines}{rev_block}\n"
        f"Texte des articles :\n"
        f"{payload}\n\n"
        "Rends UNE SEULE décision JSON conforme au schéma (raisonne dans l'ordre des clés)."
    )


def validate_classification(
    obj: dict | None,
    *,
    has_base_legislative: bool = False,
) -> tuple[bool, dict | None, str | None]:
    """Valide et normalise le JSON renvoyé par le LLM (compatible V2 et V3.5)."""
    if not isinstance(obj, dict):
        return False, None, "réponse JSON absente ou non-objet"

    cat = str(obj.get("categorie", "")).strip().upper()
    if cat not in VALID_CATEGORIES:
        return False, None, f"categorie invalide: {cat!r}"

    try:
        conf = int(round(float(obj.get("confiance", -1))))
    except Exception:
        return False, None, f"confiance invalide: {obj.get('confiance')!r}"
    conf = max(0, min(100, conf))

    action = str(obj.get("action_recommandee", "")).strip().upper()
    if action not in VALID_ACTIONS:
        action = "CONSERVER" if cat == "INDISPENSABLE" else ("ABROGER" if cat == "A_SUPPRIMER" else "SIMPLIFIER_REDACTION")
    if cat == "INDISPENSABLE" and action == "ABROGER":
        action = "CONSERVER"

    vehicle = str(obj.get("vehicule_juridique", "")).strip().upper()
    if vehicle not in VALID_VEHICLES:
        vehicle = "AUCUN" if action == "CONSERVER" else "LOI_ORDINAIRE"
    if action == "CONSERVER" and vehicle not in ("AUCUN", "NEGOCIATION_UE", "REVISION_CONSTITUTIONNELLE"):
        vehicle = "AUCUN"

    raw_flags = obj.get("drapeaux") if isinstance(obj.get("drapeaux"), list) else []
    flags = sorted({str(f).strip().upper() for f in raw_flags if str(f).strip().upper() in VALID_FLAGS})

    # Garde-fou anti-décret captif dès la validation (sauf obsolescence prouvée / coquille expirée)
    if has_base_legislative and vehicle == "DECRET_AUTONOME" and "OBSOLESCENCE_PROUVEE" not in flags:
        vehicle = "DECRET_APPLICATION_ALLEGEMENT" if action == "SIMPLIFIER_REDACTION" else "LOI_PUIS_DECRET"
        if "DECRET_APPLICATION" not in flags:
            flags = sorted(set(flags) | {"DECRET_APPLICATION"})

    raw_scores = obj.get("scores") if isinstance(obj.get("scores"), dict) else {}

    def _clamp_score(key: str, default: int = 3) -> int:
        try:
            v = int(round(float(raw_scores.get(key, default))))
            return max(1, min(5, v))
        except Exception:
            return default

    default_impact = 1 if action == "CONSERVER" else 3
    scores = {
        "necessite_ordre_public": _clamp_score("necessite_ordre_public"),
        "fardeau_bureaucratique": _clamp_score("fardeau_bureaucratique"),
        "substituabilite": _clamp_score("substituabilite"),
        "impact_economique": _clamp_score("impact_economique", default_impact),
    }

    raw_arts = obj.get("articles_cles") if isinstance(obj.get("articles_cles"), list) else []
    articles_cles = [str(a).strip() for a in raw_arts if str(a).strip()][:12]

    justification = str(obj.get("justification", "")).strip()
    if not justification:
        return False, None, "justification vide"

    alternative = str(obj.get("alternative", "")).strip() or ("aucune" if cat == "INDISPENSABLE" else "non précisée")

    public_impacte = str(obj.get("public_impacte", "")).strip().upper()
    if public_impacte not in VALID_AUDIENCES:
        public_impacte = "TOUS"

    proposition_concrete = str(obj.get("proposition_concrete", "")).strip()
    if not proposition_concrete:
        proposition_concrete = "Maintenir en l'état." if action == "CONSERVER" else ""

    normalized = {
        "categorie": cat,
        "confiance": conf,
        "action_recommandee": action,
        "vehicule_juridique": vehicle,
        "scores": scores,
        "drapeaux": flags,
        "articles_cles": articles_cles,
        "alternative": alternative,
        "justification": justification,
        "public_impacte": public_impacte,
        "proposition_concrete": proposition_concrete,
    }
    return True, normalized, None
