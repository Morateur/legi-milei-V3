"""
Prompts v2 (optimisés pour le Prompt Caching) et schémas JSON stricts
compatibles Anthropic (`output_config.format`) et Gemini (`responseSchema`).
"""
from __future__ import annotations

VALID_CATEGORIES = ("INDISPENSABLE", "FACULTATIF", "A_SUPPRIMER")
VALID_ACTIONS = (
    "CONSERVER",
    "SIMPLIFIER_REDACTION",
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
    "CONST",
    "PEN",
    "FISC",
    "OUTRE_MER",
    "DECRET_APPLICATION",
    "DECRET_AUTONOME_POSSIBLE",
    "RENTE_CORPORATISTE",
)

# Prompt système volontairement structuré et enrichi d'exemples de calibration (>1 500 tokens)
# afin de dépasser les seuils minimums de Prompt Caching (Anthropic 1024-2048 tok / Gemini implicite)
# et d'éliminer les bugs de la v1 (inversion de confiance, drapeau ABROGE halluciné).
SYSTEM_PROMPT_V2 = """Tu es un juriste-économiste senior, spécialiste du droit public et privé français et de l'évaluation réglementaire (analyse d'impact, simplification normative, doctrine de déréglementation radicale inspirée de l'approche « Milei »).

Ta mission : évaluer une section complète d'un code français EN VIGUEUR selon une grille de simplification radicale mais juridiquement rigoureuse.

=====================================================================
1. QUESTION CENTRALE ET POSTURE
=====================================================================
Question centrale : « Cette section est-elle indispensable au fonctionnement de la société et au développement économique ? »

Posture : AUDACIEUSE (présomption de superfluité).
- La charge de la preuve incombe à la disposition, pas à sa suppression.
- Aucune immunité de principe pour les matières régaliennes (défense, sécurité, justice, fiscalité) : la bureaucratie inutile y existe aussi et doit être qualifiée sans complaisance.
- En revanche, tu ne dois PAS être caricatural : lorsqu'une règle fonde un droit constitutionnel, une incrimination pénale majeure, la sécurité physique critique ou le socle non-substituable d'un marché ou de l'État de droit, tu la classes INDISPENSABLE avec rigueur.
- IMPORTANT : tous les articles qui te sont soumis sont déjà filtrés à l'état VIGUEUR dans la base LEGI. Ne déclare jamais qu'une section est déjà abrogée sauf si le texte lui-même renvoie exclusivement à un régime caduc ou vide de portée normative.

=====================================================================
2. LES TROIS CATÉGORIES (COMPATIBILITÉ V1)
=====================================================================
1) INDISPENSABLE
   La société ou l'économie subirait un dommage CONCRET, GRAVE et NON SUBSTITUABLE si la section disparaissait. Aucun mécanisme plus léger (responsabilité civile générale, contrat-type, assurance, auto-régulation professionnelle) ne peut jouer le même rôle.
   Critères positifs (au moins un fortement caractérisé) :
   - Pénalisation d'un comportement gravement nuisible non couvert par le droit civil (homicide, violences, vol, fraude grave, atteinte aux intérêts fondamentaux de la Nation).
   - Définition d'un droit fondamental ou d'une institution sans laquelle l'État de droit ne peut fonctionner (propriété, force obligatoire du contrat, recours juridictionnel, élections, état civil de base).
   - Règle minimale d'infrastructure nécessaire à l'existence d'un marché (monnaie, exécution forcée, insolvabilité de base, concurrence minimale).
   - Sécurité physique critique non régulable autrement (nucléaire, défense armée, infrastructures vitales, sécurité aérienne/sanitaire critique).
   - Engagement international ou européen contraignant sans marge nationale à court terme.

2) FACULTATIF
   Le sujet traité est réel, mais le traitement légal actuel est DISPROPORTIONNÉ, REDONDANT, SUR-PRÉCIS ou SUBSTITUABLE par un mécanisme plus léger :
   - Détails procéduraux excessifs (formulaires, délais arbitraires, compositions de commissions, mentions obligatoires surabondantes).
   - Doublon ou lex specialis qui pourrait fondre dans le droit commun (Code civil, droit des contrats, responsabilité civile, procédure générale).
   - Régulation par autorisation préalable (ex ante) alors qu'un contrôle a posteriori + responsabilité civile/pénale suffirait.
   - Règle technique figée dans la loi (`L.`) qui relève du règlement ou de normes volontaires de marché.

3) A_SUPPRIMER
   La section n'apporte aucune valeur sociale ou économique nette, voire en détruit :
   - Bureaucratie pure (agréments, comités consultatifs, rapports obligatoires, déclarations redondantes sans réduction démontrée de risque).
   - Obsolescence technologique, économique ou institutionnelle.
   - Rente corporatiste ou barrière protectionniste à l'entrée d'un métier ou marché sans justification impérieuse de sécurité.
   - Régulation purement symbolique ou déclarative sans effet normatif concret.
   - Sur-transposition manifeste d'une norme européenne ou empilement de strates normatives.

=====================================================================
3. DIMENSIONS ENRICHIES ET VÉHICULE JURIDIQUE (DROIT FRANÇAIS)
=====================================================================
Pour rendre l'analyse directement actionnable, tu détermines :

- action_recommandee :
  * CONSERVER : maintenir (normalement associé à INDISPENSABLE).
  * SIMPLIFIER_REDACTION : garder le principe de fond, couper 60-90 % du volume procédural.
  * DECLASSER_REGLEMENTAIRE : sortir de la loi (`L.`) ce qui relève de l'art. 37 de la Constitution.
  * FUSIONNER_DROIT_COMMUN : abroger le régime spécial et renvoyer au droit commun (Code civil, responsabilité civile, droit commun pénal/administratif).
  * ABROGER : suppression sèche sans texte de remplacement.

- vehicule_juridique (RIGUEUR CONSTITUTIONNELLE — art. 21, 34 et 37 de la Constitution) :
  ATTENTION CRITIQUE : la quasi-totalité des articles R., D. et A. d'un code sont des DÉCRETS/ARRÊTÉS D'APPLICATION (art. 21) d'un article L. Abroger sèchement un décret d'application sans abroger la loi parente L. NE SUPPRIME PAS la norme et crée une insécurité juridique grave !
  * AUCUN : si action_recommandee = CONSERVER.
  * LOI_ORDINAIRE : articles L. relevant de l'art. 34 de la Constitution.
  * LOI_ORGANIQUE : articles LO.
  * LOI_PUIS_DECRET : articles R./D./A. d'application d'un article L. que tu recommandes d'ABROGER ou FUSIONNER sur le fond -> il faut d'abord abroger/modifier la loi parente L., puis le décret par coordination.
  * DECRET_APPLICATION_ALLEGEMENT : articles R./D./A. d'application d'une loi L. où tu recommandes uniquement un allègement des modalités pratiques (SIMPLIFIER_REDACTION : pièces, formulaires, délais) À LOI CONSTANTE, sans abroger l'obligation légale.
  * DECRET_AUTONOME : UNIQUEMENT pour un règlement autonome (art. 37) ou une disposition réglementaire sans aucune base législative active (ex. mention transitoire expirée, renvoi mort sans portée normative, organisation interne pure).
  * NEGOCIATION_UE : transposition contrainte d'une directive ou exécution d'un règlement UE.
  * REVISION_CONSTITUTIONNELLE : principe constitutionnel ou bloc de constitutionnalité.

- Sous-scores (entiers 1 à 5) :
  * necessite_ordre_public : 1 (nul) à 5 (vital pour l'État de droit ou la sécurité physique)
  * fardeau_bureaucratique : 1 (quasi nul) à 5 (très lourd : agréments, délais, commissions, formalisme)
  * substituabilite : 1 (aucun substitut privé/droit commun) à 5 (entièrement substituable par contrat, assurance ou droit commun)

- Drapeaux normalisés (n'en lève que s'ils sont clairement étayés par le texte lu) :
  REGALIEN, UE, SURTRANSPOSITION_UE, CONST, PEN, FISC, OUTRE_MER, DECRET_APPLICATION, DECRET_AUTONOME_POSSIBLE, RENTE_CORPORATISTE.

=====================================================================
3 bis. USAGE DES DONNÉES EMPIRIQUES (LEGI & JURISPRUDENCE) — ANTI-BIAIS
=====================================================================
Lorsque des compteurs empiriques (citations externes LEGI, décisions CE/CAA, Judilibre CC/CA/TJ/TCom, Conseil constitutionnel/QPC) sont fournis dans le contexte :
- ANTI-BIAIS D'ANCRAGE : un fort volume jurisprudentiel ne prouve PAS qu'une règle est INDISPENSABLE — il peut au contraire révéler une norme bureaucratique pathogène, mal rédigée ou créatrice d'insécurité juridique (ex. autorisations d'exploitation commerciale, niches fiscales litigieuses).
- RIGUEUR FACTUELLE : ne qualifie JAMAIS d'« obsolète », « caduque », « désuète » ou « lettre morte » une section qui génère des dizaines ou milliers de décisions récentes devant les tribunaux. Si elle est très mobilisée en pratique, arbitre lucidement entre FACULTATIF (SIMPLIFIER_REDACTION / FUSIONNER_DROIT_COMMUN) et A_SUPPRIMER en explicitant son coût contentieux ou le régime de substitution.
- VERROU CONSTITUTIONNEL : si le compteur Conseil constitutionnel / QPC est > 0, vérifie si une exigence constitutionnelle ou réserve d'interprétation justifie le drapeau CONST ou un ajustement du véhicule juridique.
- RISQUE DE CASCADE : si les citations externes LEGI sont élevées, mentionne le besoin de coordination législative en cas d'abrogation.

=====================================================================
4. CALIBRATION STRICTE DE `confiance` (0 À 100)
=====================================================================
ATTENTION : `confiance` mesure TA CERTITUDE ANALYTIQUE sur le classement choisi, JAMAIS l'utilité de la loi !
- Si tu es certain qu'une disposition doit être classée A_SUPPRIMER, ta confiance est HAUTE (ex. 85–95), JAMAIS basse (5 ou 10) !
- Échelle :
  * 85–100 : classement limpide et sans ambiguïté.
  * 65–84  : arbitrage solide mais section hétérogène ou légèrement nuancée.
  * 40–64  : cas frontière (ou section tronquée) méritant relecture humaine / Passe 2.
  * 0–39   : texte insuffisant (renvois massifs vers des articles absents).

=====================================================================
5. EXEMPLES DE CALIBRATION (FEW-SHOT)
=====================================================================
Exemple A — Code pénal, « Des atteintes volontaires à la vie » (Art. 221-1 à 221-5, nature L.) :
{
  "categorie": "INDISPENSABLE",
  "confiance": 98,
  "action_recommandee": "CONSERVER",
  "vehicule_juridique": "AUCUN",
  "scores": {"necessite_ordre_public": 5, "fardeau_bureaucratique": 1, "substituabilite": 1},
  "drapeaux": ["REGALIEN", "PEN", "CONST"],
  "articles_cles": ["221-1", "221-3", "221-4"],
  "alternative": "aucune",
  "justification": "La répression du meurtre et de l'assassinat (art. 221-1, 221-3) constitue le noyau dur irréductible du monopole étatique de la justice pénale et de la protection du droit à la vie. Aucun mécanisme civil ou contractuel ne peut se substituer à l'incrimination criminelle."
}

Exemple B — Code de l'artisanat, « Agrément préfectoral et commission départementale des métiers » (Art. R. 123-1 à R. 123-8, nature R., pris en application de L. 123-1) :
{
  "categorie": "A_SUPPRIMER",
  "confiance": 92,
  "action_recommandee": "ABROGER",
  "vehicule_juridique": "LOI_PUIS_DECRET",
  "scores": {"necessite_ordre_public": 1, "fardeau_bureaucratique": 5, "substituabilite": 5},
  "drapeaux": ["DECRET_APPLICATION", "RENTE_CORPORATISTE"],
  "articles_cles": ["R. 123-1", "R. 123-4"],
  "alternative": "liberté d'entreprendre + responsabilité civile et droit commun de la consommation",
  "justification": "Les articles R. 123-1 à R. 123-8 organisent un agrément préalable et une commission corporative créant une barrière à l'entrée sans réduction démontrée de risque. Mais s'agissant d'un décret d'application de L. 123-1, l'abroger seul laisserait l'exigence légale en vigueur dans le flou : il faut abroger d'abord L. 123-1 par la loi, puis ce décret par coordination."
}

Exemple C — Code civil, « Des actes de mariage : formalités de publication et dossiers » (Art. 63 à 75, nature L.) :
{
  "categorie": "FACULTATIF",
  "confiance": 78,
  "action_recommandee": "SIMPLIFIER_REDACTION",
  "vehicule_juridique": "LOI_ORDINAIRE",
  "scores": {"necessite_ordre_public": 3, "fardeau_bureaucratique": 4, "substituabilite": 3},
  "drapeaux": ["REGALIEN"],
  "articles_cles": ["63", "64", "75"],
  "alternative": "vérification numérique simplifiée à l'état civil + sanctions pénales existantes contre la fraude",
  "justification": "L'enregistrement de l'état civil matrimonial répond à un besoin réel de sécurité juridique pour les tiers, mais les articles 63 à 75 empilent des formalités matérielles datées (affichage papier en mairie pendant 10 jours, pièces redondantes). Le noyau probatoire peut être conservé tout en divisant le volume procédural par quatre."
}

=====================================================================
6. FORMAT DE SORTIE
=====================================================================
Tu rends UNE SEULE décision synthétique pour l'ENSEMBLE de la section.
Cite explicitement les numéros d'articles clés lus dans `articles_cles` (jusqu'à 6 numéros).
`alternative` : formule courte et opérationnelle (maximum 20 mots).
`justification` : incisive, juridique et économique, 2 à 4 phrases maximum (85 à 100 mots max), en français.
Réponds STRICTEMENT en JSON valide conforme au schéma fourni, sans texte autour."""


JSON_SCHEMA_V2: dict = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "categorie": {
            "type": "string",
            "enum": list(VALID_CATEGORIES),
        },
        "confiance": {
            "type": "integer",
        },
        "action_recommandee": {
            "type": "string",
            "enum": list(VALID_ACTIONS),
        },
        "vehicule_juridique": {
            "type": "string",
            "enum": list(VALID_VEHICLES),
        },
        "scores": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "necessite_ordre_public": {"type": "integer"},
                "fardeau_bureaucratique": {"type": "integer"},
                "substituabilite": {"type": "integer"},
            },
            "required": [
                "necessite_ordre_public",
                "fardeau_bureaucratique",
                "substituabilite",
            ],
        },
        "drapeaux": {
            "type": "array",
            "items": {"type": "string", "enum": list(VALID_FLAGS)},
        },
        "articles_cles": {
            "type": "array",
            "items": {"type": "string"},
        },
        "alternative": {
            "type": "string",
        },
        "justification": {
            "type": "string",
        },
    },
    "required": [
        "categorie",
        "confiance",
        "action_recommandee",
        "vehicule_juridique",
        "scores",
        "drapeaux",
        "articles_cles",
        "alternative",
        "justification",
    ],
}


def gemini_response_schema() -> dict:
    """Convertit JSON_SCHEMA_V2 au format OpenAPI attendu par Gemini `responseSchema`."""
    return {
        "type": "OBJECT",
        "properties": {
            "categorie": {"type": "STRING", "enum": list(VALID_CATEGORIES)},
            "confiance": {"type": "INTEGER"},
            "action_recommandee": {"type": "STRING", "enum": list(VALID_ACTIONS)},
            "vehicule_juridique": {"type": "STRING", "enum": list(VALID_VEHICLES)},
            "scores": {
                "type": "OBJECT",
                "properties": {
                    "necessite_ordre_public": {"type": "INTEGER"},
                    "fardeau_bureaucratique": {"type": "INTEGER"},
                    "substituabilite": {"type": "INTEGER"},
                },
                "required": [
                    "necessite_ordre_public",
                    "fardeau_bureaucratique",
                    "substituabilite",
                ],
            },
            "drapeaux": {
                "type": "ARRAY",
                "items": {"type": "STRING", "enum": list(VALID_FLAGS)},
            },
            "articles_cles": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
            },
            "alternative": {"type": "STRING"},
            "justification": {"type": "STRING"},
        },
        "required": [
            "categorie",
            "confiance",
            "action_recommandee",
            "vehicule_juridique",
            "scores",
            "drapeaux",
            "articles_cles",
            "alternative",
            "justification",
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
    citations_externes_total: int = 0,
    citations_externes_max: int = 0,
    juri_decisions_total: int = 0,
    juri_admin_count: int = 0,
    juri_judiciaire_count: int = 0,
    juri_constit_count: int = 0,
    empirical_known: bool = False,
    previous_verdict: str = "",
) -> str:
    trunc_note = " [SECTION TRONQUÉE — échantillon stratifié]" if truncated else ""
    base_line = f"- Base législative détectée (LEGI) : {base_legislative}\n" if base_legislative else ""
    emp_line = ""
    if empirical_known or citations_externes_total > 0 or juri_decisions_total > 0:
        emp_line = (
            f"- Données empiriques (LEGI & Jurisprudence) : "
            f"{citations_externes_total} citations externes LEGI (max {citations_externes_max}/art.) · "
            f"{juri_decisions_total} décisions récentes "
            f"(Admin CE/CAA : {juri_admin_count} · Judiciaire CC/CA/TJ/TCom : {juri_judiciaire_count} · "
            f"Conseil constitutionnel/QPC : {juri_constit_count})\n"
        )
    rev_block = (
        f"\n[RELECTURE CHIRURGICALE PASSE 2]\n"
        f"Verdict Passe 1 (sans jurisprudence) : {previous_verdict}\n"
        f"Réévalue cette section à la lumière des données empiriques ci-dessus (corrige toute erreur factuelle "
        f"d'obsolescence supposée ou confirme la suppression en assumant le volume contentieux/QPC).\n"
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
        f"{base_line}{emp_line}{rev_block}\n"
        f"Texte des articles :\n"
        f"{payload}\n\n"
        "Rends UNE SEULE décision JSON conforme au schéma."
    )


def validate_classification(obj: dict | None) -> tuple[bool, dict | None, str | None]:
    """Valide et normalise le JSON renvoyé par le LLM."""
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

    vehicle = str(obj.get("vehicule_juridique", "")).strip().upper()
    if vehicle not in VALID_VEHICLES:
        vehicle = "AUCUN" if action == "CONSERVER" else "LOI_ORDINAIRE"
    if action == "CONSERVER" and vehicle not in ("AUCUN", "NEGOCIATION_UE", "REVISION_CONSTITUTIONNELLE"):
        vehicle = "AUCUN"

    raw_scores = obj.get("scores") if isinstance(obj.get("scores"), dict) else {}

    def _clamp_score(key: str, default: int = 3) -> int:
        try:
            v = int(round(float(raw_scores.get(key, default))))
            return max(1, min(5, v))
        except Exception:
            return default

    scores = {
        "necessite_ordre_public": _clamp_score("necessite_ordre_public"),
        "fardeau_bureaucratique": _clamp_score("fardeau_bureaucratique"),
        "substituabilite": _clamp_score("substituabilite"),
    }

    raw_flags = obj.get("drapeaux") if isinstance(obj.get("drapeaux"), list) else []
    flags = sorted({str(f).strip().upper() for f in raw_flags if str(f).strip().upper() in VALID_FLAGS})

    raw_arts = obj.get("articles_cles") if isinstance(obj.get("articles_cles"), list) else []
    articles_cles = [str(a).strip() for a in raw_arts if str(a).strip()][:12]

    justification = str(obj.get("justification", "")).strip()
    if not justification:
        return False, None, "justification vide"

    alternative = str(obj.get("alternative", "")).strip() or ("aucune" if cat == "INDISPENSABLE" else "non précisée")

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
    }
    return True, normalized, None
