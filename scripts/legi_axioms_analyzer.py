#!/usr/bin/env python3
"""
Étage 3 — Axiomes Racines, Indétermination & Contradictions Verticales (V4 — 0 €, 100 % déterministe).

Implémente une « variante légère de l'axiomatisation du Droit » sur l'ensemble des 69 codes officiels
(159 121 articles en vigueur) croisés avec la jurisprudence réelle (CE/CAA, Cour de cassation, Conseil
constitutionnel) :

  Axe 1 — Zones à forte interprétation (Indétermination textuelle × Contentieux réel) :
    - Standards flous / notions-cadres (« délai raisonnable », « motif légitime », « intérêt général »,
      « manifestement disproportionné », « bonne foi », « force majeure », etc.)
    - Empilement d'exceptions (« sous réserve de », « sans préjudice de », « par dérogation à », « nonobstant »)
    - Pouvoir discrétionnaire & profondeur des renvois croisés
    - Corrélation empirique prouvée avec la jurisprudence réelle (CE/CAA, CASS, CONSTIT) :
      « Usines à contentieux » vs « Bombes à interprétation » (dormantes, 0 décision)

  Axe 2 — Cartographie des Axiomes Racines & Définitions Contradictoires Inter-Codes :
    - Extraction mathématique par le graphe des citations LEGI (in_degree élevé, out_degree faible,
      position de tête / principe directeur) des véritables « axiomes racines » du droit français
    - Extraction systématique des définitions légales (« Au sens du présent code, on entend par... »)
      et détection des concepts polymorphes définis différemment d'un code à l'autre (divergences
      textuelles et conflits de seuils numériques)

  Axe 3 — Contradictions Verticales (Axiomes Constitutionnels & Principes Directeurs → Règles Dérivées) :
    - C1 INCOMPETENCE_NEGATIVE       (Art. 34 Const.) : article L. déléguant une règle substantielle
                                       au décret sans fixer de critère ni de plafond
    - C2 SANCTION_AUTOMATIQUE        (Art. 8 DDHC) : sanction/déchéance/interdiction « de plein droit »
                                       ou automatique sans modulation ni relèvement par le juge
    - C3 DEROGATION_REGLEMENTAIRE_LOI (Hiérarchie des normes) : article R./D./A. dérogeant à un article L.
                                       dont le texte ne comporte aucune habilitation réglementaire à déroger
    - C4 EROSION_PRINCIPE_DIRECTEUR   : dérogations explicites (« par dérogation à », « nonobstant »)
                                       venant grignoter les articles fondateurs / axiomes racines d'un code
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import html
import json
import math
from pathlib import Path
import re
import sys
import tarfile
import xml.etree.ElementTree as ET

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.codes import CODES
from scripts.audit_jurisprudence import (
    _CANDIDATE_ART_RE,
    _NOISE_SUBITEM_RE,
    _NOISE_TAIL_RE,
    build_code_alias_matcher,
    normalize_art_num,
    strip_accents_lower,
)

_TAG_RE = re.compile(r"<[^>]+>")
_WORD_RE = re.compile(r"[a-z0-9]{2,}")

# =============================================================================
# AXE 1 — INDICATEURS D'INDÉTERMINATION / FORTE INTERPRÉTATION
# =============================================================================

# Standards juridiques ouverts / notions-cadres (texte normalisé sans accent)
FUZZY_STANDARDS: list[tuple[str, re.Pattern]] = [
    ("délai/mesure raisonnable", re.compile(r"\b(?:delai|temps|mesure|mesures|prix|cout|couts|frais|proportion|conditions?)\s+raisonnables?\b")),
    ("motif légitime / sérieux / impérieux", re.compile(r"\bmotifs?\s+(?:legitimes?|serieux|imperieux|graves?)\b")),
    ("cause réelle et sérieuse", re.compile(r"\bcause\s+reelle\s+et\s+serieuse\b")),
    ("faute grave / lourde / inexcusable", re.compile(r"\bfaute\s+(?:grave|lourde|inexcusable|caracterisee)\b")),
    ("intérêt général / public / supérieur", re.compile(r"\binteret\s+(?:general|public|superieur|legitime)\b")),
    ("ordre public / bonnes mœurs", re.compile(r"\b(?:ordre\s+public|bonnes\s+moeurs)\b")),
    ("bonne / mauvaise foi", re.compile(r"\b(?:bonne|mauvaise)\s+foi\b")),
    ("manifestement (disproportionné/excessif/illégal…)", re.compile(
        r"\bmanifestement\s+(?:disproportionn|excessi|illegal|insuffisan|inadapte|incompatible|contraire|errone|abusi|injustifie|infonde|deraisonnable)"
    )),
    ("atteinte / trouble / préjudice / danger grave", re.compile(
        r"\b(?:atteinte|trouble|prejudice|danger|risque|manquement|menace)\s+(?:grave|serieuse?|majeure?|significati)"
    )),
    ("urgence impérieuse / circonstances exceptionnelles", re.compile(
        r"\b(?:urgence\s+(?:imperieuse|absolue)|circonstances\s+exceptionnelles|force\s+majeure)\b"
    )),
    ("garanties / moyens / caractère suffisant", re.compile(
        r"\b(?:garanties|moyens|elements|conditions|niveau|caractere)\s+suffisant[es]?\b"
    )),
    ("proportionné / proportionnalité", re.compile(r"\b(?:proportionne[es]?|proportionnalite|disproportionne[es]?|disproportion)\b")),
    ("équitable / abusif / excessif", re.compile(r"\b(?:equitables?|abusif|abusive|abusifs|abusives|caractere\s+excessif)\b")),
    ("normalement prévisible / diligence normale", re.compile(r"\b(?:normalement\s+previsible|diligence\s+normale|soins?\s+raisonnables?|bon\s+pere\s+de\s+famille)\b")),
    ("caractère sérieux / significatif", re.compile(r"\bcaractere\s+(?:serieux|significatif|substantiel|grave|manifeste)\b")),
]

# Clauses d'exception / empilement de réserves
EXCEPTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("sous réserve", re.compile(r"\bsous\s+reserve\s+(?:de|des|du|d'|qu)")),
    ("sans préjudice", re.compile(r"\bsans\s+prejudice\s+(?:de|des|du|d')")),
    ("par dérogation", re.compile(r"\bpar\s+derogation\s+(?:a|au|aux)")),
    ("nonobstant", re.compile(r"\bnonobstant\b")),
    ("sauf / à moins que", re.compile(r"\b(?:a\s+moins\s+que|sauf\s+(?:si|lorsque|cas|disposition|stipulation|motif|convention|accord))\b")),
]

# Marqueurs de pouvoir discrétionnaire / appréciation ouverte
DISCRETION_RE = re.compile(
    r"\b(?:peut\s+(?:autoriser|deroger|accorder|decider|imposer|prescrire|suspendre|retirer|refuser|adapter|moduler)|"
    r"apprecie\b|s'il\s+estime|si\s+elle\s+estime|lorsqu'il\s+estime|en\s+tant\s+que\s+de\s+besoin|"
    r"le\s+cas\s+echeant|dans\s+la\s+mesure\s+du\s+possible)\b"
)

# Citations (mêmes patterns éprouvés que legi_linter.py)
_SAFE_SEG = r"(?:[^.;:\n()]|(?<=\b[lrdan])\.|(?<=\blo)\.|(?<=\bal)\.|(?<=\bart)\.|(?<=\bpar)\.)"
_SAME_CODE_RE = re.compile(
    rf"\barticles?\s+(?P<arts>{_SAFE_SEG}{{1,110}}?)\s+du\s+present\s+code(?![a-z0-9])",
    re.IGNORECASE,
)
_IMPLICIT_PREFIXED_RE = re.compile(
    r"\b(?:l'article|aux\s+articles?|de\s+l'article|des\s+articles?|a\s+l'article)\s+"
    r"(?P<num>(?:LO|L|R|D|A)\.?\s*\*?\s*\d{1,4}(?:-\d+)+)",
    re.IGNORECASE,
)
_OTHER_TEXT_AFTER_RE = re.compile(
    r"^\s*(?:,|et\s+[^.;]{1,60})?\s*(?:du\s+code|de\s+la\s+loi|de\s+l'ordonnance|du\s+decret|"
    r"du\s+livre|du\s+traite|de\s+la\s+directive|du\s+reglement|du\s+cgi|du\s+lpf|du\s+cgct|du\s+cch)",
    re.IGNORECASE,
)
_NON_LIST_WORD_RE = re.compile(
    r"\b(?:est|sont|peut|peuvent|doit|doivent|fait|font|fixe|fixee|determine|prevu|prevue|mentionne|"
    r"applique|appliquent|ce|cette|ces|lorsque|quand|qui|que|dont|pour|par|sur|sous|dans|avec|sans)\b",
    re.IGNORECASE,
)

# =============================================================================
# AXE 2 — AXIOMES RACINES & DÉFINITIONS LÉGALES INTER-CODES
# =============================================================================

_PRINCIPLE_SECTION_RE = re.compile(
    r"(?:dispositions?\s+(?:preliminaires?|generales?|liminaires?)|principes?\s+(?:generaux|directeurs?|fondamentaux)|"
    r"definitions?|champ\s+d'application|titre\s+preliminaire|livre\s+preliminaire)",
    re.IGNORECASE,
)
_PRINCIPLE_TEXT_RE = re.compile(
    r"\b(?:au\s+sens\s+du\s+present\s+code|toute\s+personne\s+a\s+droit|nul\s+ne\s+peut|"
    r"la\s+liberte\s+(?:de|d'|du)|sont\s+soumis\s+aux\s+principes|principes?\s+de\s+liberte|"
    r"egalite\s+de\s+traitement|tout\s+fait\s+quelconque|la\s+loi\s+ne\s+dispose|"
    r"garantit\s+le\s+droit|a\s+pour\s+objet\s+de\s+garantir|constitue\s+un\s+droit\s+fondamental|"
    r"respect\s+de\s+la\s+vie\s+privee|la\s+propriete\s+est\s+le\s+droit|nul\s+n'est\s+penalement)\b",
    re.IGNORECASE,
)
_ROOT_NUM_RE = re.compile(r"^(?:LO|L)?(?:[1-9]|1[0-5]|100-1|110-1|111-1|111-2|111-3|111-4|1-1|1-2|2-1|3-1)$")

# Extraction haute précision des définitions légales explicites (sur texte original avec accents/guillemets)
_DEF_ON_ENTEND_PAR_QUOTED = re.compile(
    r"on\s+entend\s+par\s*[«\"]([^»\"\n]{3,65})[»\"]\s*(?:[,:]|\s+(?:tout|toute|tous|toutes|le|la|les|l'|un|une|des|ce|celui|celle|l'ensemble|une\s+personne|toute\s+personne))",
    re.IGNORECASE,
)
_DEF_AU_SENS_ON_ENTEND = re.compile(
    r"au\s+sens\s+du\s+pr[eé]sent\s+(?:code|livre|titre|chapitre|article|section)[^.;:\n]{0,35},?\s+"
    r"on\s+entend\s+par\s+(?:[«\"]([^»\"\n]{3,65})[»\"]|([^.,;:\n«»\"()]{3,48}?))\s*"
    r"(?:[:,]|\s+(?:tout|toute|tous|toutes|l'ensemble|une\s+personne|toute\s+personne|le\s+fait|un\s+syst[eè]me|un\s+contrat|un\s+service|une\s+activit[eé]|un\s+bien|un\s+produit|une\s+entreprise|un\s+[eé]tablissement|une\s+op[eé]ration|un\s+acte))",
    re.IGNORECASE,
)
_DEF_GLOSSARY_ITEM_QUOTED = re.compile(
    r"^\s*\d+[°º]\s*(?:par\s+)?[«\"]([^»\"\n]{3,65})[»\"]\s*[:,\-–—]\s*(.{20,380})",
    re.IGNORECASE,
)
_DEF_GLOSSARY_ITEM_PLAIN = re.compile(
    r"^\s*\d+[°º]\s*(?:par\s+)?([A-ZÀÂÄÉÈÊËÏÎÔÖÙÛÜÇ][a-zàâäéèêëïîôöùûüçœæ'’\-\s]{2,48}?)\s*:\s*(.{20,380})",
)
_DEF_EST_CONSIDERE = re.compile(
    r"(?:au\s+sens\s+du\s+pr[eé]sent\s+(?:code|livre|titre|chapitre|article|section)[^.;:\n]{0,30},?\s+)"
    r"(?:est\s+consid[eé]r[eé]e?\s+comme|sont\s+consid[eé]r[eé]e?s?\s+comme|constitue\s+un[e]?)\s+"
    r"(?:un[e]?\s+|des\s+|le\s+|la\s+|les\s+|l')?(?:[«\"]([^»\"\n]{3,60})[»\"]|([^.,;:\n«»\"()]{3,45}?))\s+"
    r"(?:tout|toute|tous|toutes|la\s+personne|toute\s+personne|l'entreprise|le\s+contrat|le\s+fait|le\s+bien|le\s+produit|le\s+service|celui|celle|ceux)",
    re.IGNORECASE,
)

_DEF_BAD_TERM_RE = re.compile(
    r"\b(?:article|articles|present|presente|dispositions?|alinea|chapitre|section|titre|livre|"
    r"code|decret|arrete|loi|reglement|directive|celui|celle|ceux|celles|qui|que|dont|lorsque|"
    r"toutefois|cependant|notamment|egalement|mentionne|prevu|prevue|ci-apres|ci-dessus|suivant|"
    r"est|sont|peut|peuvent|doit|doivent|fait|font|avoir|etre|expression|terme|notion)\b",
    re.IGNORECASE,
)
_DEF_LEAD_ART_RE = re.compile(r"^(?:l'|le\s+|la\s+|les\s+|un\s+|une\s+|des\s+|d'|du\s+|de\s+la\s+|de\s+l'|des\s+)", re.IGNORECASE)

_FR_STOPWORDS = {
    "dans", "pour", "avec", "sans", "sous", "entre", "vers", "chez", "par", "sur", "aux", "des",
    "les", "une", "est", "sont", "etre", "avoir", "fait", "font", "peut", "peuvent", "doit",
    "doivent", "tout", "toute", "tous", "toutes", "cette", "cet", "ces", "son", "ses", "leur",
    "leurs", "qui", "que", "dont", "ou", "mais", "donc", "car", "comme", "plus", "moins",
    "aussi", "ainsi", "autre", "autres", "meme", "memes", "sens", "present", "presente",
    "code", "livre", "titre", "chapitre", "section", "article", "articles", "entend",
    "personne", "personnes", "mentionne", "mentionnee", "mentionnes", "prevu", "prevue",
    "prevus", "prevues", "disposition", "dispositions", "alinea", "lorsque", "soit", "selon",
    "elle", "elles", "celui", "celle", "ceux", "celles", "apres", "avant", "fin", "fins",
}

_THRESHOLD_RE = re.compile(
    r"\b(\d[\d\s.,]{0,12})\s*(euros?|€|%|pour\s*cent|salaries?|habitants?|jours?|mois|ans?|annees?|heures?|m2|m²|metres?|kilometres?|tonnes?|watts?|kw|mw)\b",
    re.IGNORECASE,
)

# =============================================================================
# AXE 3 — CONTRADICTIONS VERTICALES (AXIOMES CONSTITUTIONNELS → RÈGLES DÉRIVÉES)
# =============================================================================

# C1 : Incompétence négative (Art. 34 Const.) — chèque en blanc substantiel au décret
_C1_BOILERPLATE_RE = re.compile(
    r"(?:modalites\s+d'application|modalites\s+de\s+mise\s+en\s+oeuvre|conditions\s+d'application\s+(?:du\s+present|de\s+la\s+presente)|"
    r"loi\s+de\s+finances|commission\s+des\s+sanctions|regime\s+comptable|regime\s+indemnitaire|"
    r"procedure\s+suivie|liste\s+des\s+autorites|composition\s+et\s+le\s+fonctionnement)",
    re.IGNORECASE,
)
_C1_DECRET_DELEG_RE = re.compile(
    r"\b(?:un\s+decret(?:\s+en\s+conseil\s+d'etat)?\s+(?:fixe|determine|definit|etablit|arrete|prevoit|reglemente)|"
    r"(?:sont|est)\s+(?:fixes?|determines?|definis?|etablis?|reglementes?)\s+par\s+decret(?:\s+en\s+conseil\s+d'etat)?)\b",
    re.IGNORECASE,
)
_C1_SUBSTANTIVE_MATTER_RE = re.compile(
    r"\b(?:sanctions?|amendes?|penalites?|peines?|infractions?|contraventions?|"
    r"taux|tarifs?|baremes?|plafonds?|montants?|redevances?|cotisations?|taxes?|impots?|contributions?|"
    r"interdictions?|autorisations?|agrements?|licences?|habilitations?|retraits?|suspensions?|derogations?|"
    r"obligations?|responsabilite|seuils?|criteres?)\b",
    re.IGNORECASE,
)
_C1_FRAMING_RE = re.compile(
    r"(?:\b\d+\s*(?:%|euros?|ans?|mois|jours?|salaries?|habitants?)|\bplafonne|\bau\s+maximum|\bau\s+plus|\bdans\s+la\s+limite\s+de|"
    r"\bcompte\s+tenu\s+de|\ben\s+fonction\s+de|\bproportionne|\barticles?\s+(?:lo|l)\.?\s*\d)",
    re.IGNORECASE,
)

# C2 : Sanction / déchéance automatique sans modulation (Art. 8 DDHC — QPC classique)
# Exige que la sanction punitive soit l'EFFET direct (après le déclencheur automatique, pas la cause d'une dissolution mécanique !)
_C2_EFFECT_RE = re.compile(
    r"\b(?P<trigger>entraine\s+de\s+plein\s+droit|emporte\s+de\s+plein\s+droit|est\s+frappe[e]?\s+de\s+plein\s+droit|"
    r"sont\s+frappes?\s+de\s+plein\s+droit|emporte\s+automatiquement|entraine\s+automatiquement|"
    r"est\s+automatiquement|decheance\s+de\s+plein\s+droit|incapacite\s+de\s+plein\s+droit|"
    r"interdiction\s+de\s+plein\s+droit|radiation\s+de\s+plein\s+droit|retrait\s+de\s+plein\s+droit)"
    r"[^.;\n]{0,65}?"
    r"(?P<sanction>interdiction\s+(?:d'exercer|de\s+gerer|de\s+diriger|d'administrer|de\s+soumissionner|des\s+droits)|"
    r"ineligibilite|decheance|incapacite|radiation|exclusion|retrait\s+(?:de\s+l'agrement|de\s+l'autorisation|de\s+la\s+licence|du\s+permis|de\s+l'habilitation)|"
    r"fermeture|amende|majoration|destitution|revocation|cessation\s+de\s+l'agrement|perte\s+de\s+(?:la\s+qualite|l'agrement|son\s+mandat))",
    re.IGNORECASE,
)
_C2_MODULATION_RE = re.compile(
    r"\b(?:sauf\s+decision\s+contraire|peut\s+(?:relever|prononcer|decider|moduler|reduire|ecarter)|"
    r"releve[er]?\s+de\s+(?:cette|l')?(?:incapacite|interdiction|decheance)|"
    r"au\s+maximum|au\s+plus|dans\s+la\s+limite\s+de|compte\s+tenu\s+de\s+la\s+gravite|"
    r"decision\s+motivee|apres\s+mise\s+en\s+demeure|apres\s+avoir\s+(?:recueilli|mis\s+en\s+mesure)|"
    r"sous\s+reserve\s+d'une\s+decision|a\s+moins\s+que\s+le\s+(?:juge|tribunal)|"
    r"en\s+cas\s+de\s+deces|en\s+cas\s+de\s+dissolution|liquidation\s+judiciaire|dissolution\s+de\s+celle-ci|"
    r"decheance\s+du\s+terme)\b",
    re.IGNORECASE,
)

# C3 & C4 : Dérogations explicites (autorise le point dans "L.", "R.", "D.", "A.", "LO.")
_DEROG_CITE_RE = re.compile(
    r"\b(?P<verb>par\s+derogation\s+(?:a|au|aux)|nonobstant(?:\s+les\s+dispositions\s+(?:de|des))?|"
    r"ne\s+s'appliquent?\s+pas\s+(?:a|aux))\s+"
    r"(?:les\s+dispositions\s+(?:de\s+|des\s+)?|aux\s+dispositions\s+(?:de\s+|des\s+)?)?"
    r"(?:l'article|aux\s+articles?|les\s+articles?|des\s+articles?)\s+"
    r"(?P<arts>(?:[^,.;:\n()]|(?<=\b[lrdan])\.|(?<=\blo)\.){1,85})",
    re.IGNORECASE,
)
_L_HABILITATION_RE = re.compile(
    r"\b(?:decret|voie\s+reglementaire|arrete|pouvoir\s+reglementaire|autorite\s+reglementaire|"
    r"peut\s+deroger|peuvent\s+deroger|par\s+derogation|derogations?|sauf\s+dispositions?\s+reglementaires?|"
    r"modalites\s+d'application|conditions\s+fixees|conditions\s+prevues)\b",
    re.IGNORECASE,
)

# Codes non préfixés qui sont en réalité réglementaires (décrets) : un R./D. peut y déroger !
_UNPREFIXED_REGULATORY_CODES = {
    "code_proc_civ",        # Décret n° 75-1123 (Code de procédure civile)
    "code_deontologie_arch",
    "code_disciplinaire_maritime",
}


def is_regulatory_num(norm_num: str) -> bool:
    return bool(re.match(r"^(?:R|D|A)\d", norm_num))


def is_legislative_article(norm_num: str, code_slug: str, prefixed_codes: set[str]) -> bool:
    if re.match(r"^(?:LO|L)\d", norm_num):
        return True
    if is_regulatory_num(norm_num):
        return False
    if code_slug in prefixed_codes or code_slug in _UNPREFIXED_REGULATORY_CODES:
        return False
    if "annexe" in code_slug:
        return False
    return True


def _extract_nums_from_chunk(chunk: str) -> list[str]:
    cleaned = _NOISE_SUBITEM_RE.sub(" ", chunk)
    cleaned = _NOISE_TAIL_RE.sub(" ", cleaned)
    out: list[str] = []
    for cm in _CANDIDATE_ART_RE.finditer(cleaned):
        n = normalize_art_num(cm.group(1))
        if n and len(n) <= 22:
            out.append(n)
    return out


def _normalize_concept_term(raw: str) -> str | None:
    s = " ".join(raw.split()).strip(" ,.;:«»\"'()[]-–—")
    s = _DEF_LEAD_ART_RE.sub("", s).strip(" ,.;:«»\"'()[]-–—")
    if not s or len(s) < 3 or len(s) > 55:
        return None
    norm = strip_accents_lower(s)
    if _DEF_BAD_TERM_RE.search(norm):
        return None
    words = norm.split()
    if not (1 <= len(words) <= 6):
        return None
    if any(ch.isdigit() for ch in norm):
        return None
    # Lemmatisation légère singulier/pluriel sur mots > 3 lettres (hors mots en -s invariables)
    invar = {"tiers", "fonds", "frais", "corps", "cours", "pays", "bois", "mois", "poids", "avis", "devis", "temps", "sens", "prix", "taux", "flux", "gaz", "cas", "bas", "bras", "dos"}
    norm_words = []
    for w in words:
        if len(w) > 4 and w.endswith("aux"):
            w = w[:-3] + "al"
        elif len(w) > 3 and w.endswith("s") and w not in invar and not w.endswith("ss") and not w.endswith("is"):
            w = w[:-1]
        norm_words.append(w)
    key = " ".join(norm_words)
    if len(key) < 3:
        return None
    return key


def _significant_tokens(text: str) -> set[str]:
    norm = strip_accents_lower(text)
    return {w for w in _WORD_RE.findall(norm) if len(w) >= 4 and w not in _FR_STOPWORDS}


def _extract_thresholds(text: str) -> list[str]:
    norm = strip_accents_lower(text)
    found: list[str] = []
    for m in _THRESHOLD_RE.finditer(norm):
        val = re.sub(r"\s+", "", m.group(1)).replace(",", ".")
        unit = m.group(2).strip().rstrip("s")
        found.append(f"{val} {unit}")
    return sorted(set(found))[:6]


def extract_legal_definitions(art: dict) -> list[dict]:
    """Extrait les définitions légales explicites d'un article VIGUEUR."""
    text = art["text"]
    norm = strip_accents_lower(text)
    if "entend par" not in norm and "considere" not in norm and "au sens du present" not in norm and "pour l'application de" not in norm:
        return []
    if "annexe" in art["code_slug"] or art["num"].lower().startswith("annexe"):
        return []

    defs: list[dict] = []
    seen_terms: set[str] = set()

    def _add_snippet(raw_term: str, snippet_raw: str) -> None:
        key = _normalize_concept_term(raw_term)
        if not key or key in seen_terms:
            return
        snippet = " ".join(snippet_raw.split())[:360]
        if len(snippet) < 28:
            return
        seen_terms.add(key)
        defs.append({
            "concept_key": key,
            "raw_term": " ".join(raw_term.split()).strip(" «»\"'"),
            "code_slug": art["code_slug"],
            "art_id": art["art_id"],
            "art_num": art["num"],
            "norm_num": art["norm_num"],
            "date_debut": art.get("date_debut", ""),
            "snippet": snippet,
            "tokens": _significant_tokens(snippet),
            "thresholds": _extract_thresholds(snippet),
        })

    def _add_from_text(src_str: str, raw_term: str, start: int, end: int) -> None:
        sent_end = src_str.find(".", end)
        if sent_end == -1 or sent_end - start > 360:
            sent_end = min(len(src_str), start + 340)
        else:
            sent_end += 1
        _add_snippet(raw_term, src_str[max(0, start - 15) : sent_end])

    # 1. Listes glossaires numérotées dans un article de définition ("Au sens du présent..." / "on entend par :")
    is_glossary_art = "on entend par" in norm or ("au sens du present" in norm and "1°" in text)
    if is_glossary_art:
        for para in (art.get("paragraphs") or []):
            m = _DEF_GLOSSARY_ITEM_QUOTED.match(para)
            if m:
                _add_snippet(m.group(1), para)
                continue
            m2 = _DEF_GLOSSARY_ITEM_PLAIN.match(para)
            if m2:
                _add_snippet(m2.group(1), para)

    # 2. "on entend par « ... »"
    if "entend par" in norm:
        for m in _DEF_ON_ENTEND_PAR_QUOTED.finditer(text):
            _add_from_text(text, m.group(1), m.start(), m.end())

    # 3. "Au sens du présent code/livre/..., on entend par ..."
    if "au sens du present" in norm and "entend par" in norm:
        for m in _DEF_AU_SENS_ON_ENTEND.finditer(text):
            raw_t = m.group(1) or m.group(2) or ""
            if raw_t:
                _add_from_text(text, raw_t, m.start(), m.end())

    # 4. "Au sens du présent..., est considéré comme ..."
    if "au sens du present" in norm and ("considere" in norm or "constitue" in norm):
        for m in _DEF_EST_CONSIDERE.finditer(text):
            raw_t = m.group(1) or m.group(2) or ""
            if raw_t:
                _add_from_text(text, raw_t, m.start(), m.end())

    return defs


def score_article_ambiguity(art: dict, out_refs: int) -> dict:
    """Calcule le score d'indétermination textuelle (0-100) d'un article."""
    norm = strip_accents_lower(art["text"])
    words = _WORD_RE.findall(norm)
    word_count = max(1, len(words))

    fuzzy_labels: list[str] = []
    fuzzy_occ = 0
    for lbl, pat in FUZZY_STANDARDS:
        hits = pat.findall(norm)
        if hits:
            fuzzy_labels.append(lbl)
            fuzzy_occ += len(hits)

    exc_labels: list[str] = []
    exc_occ = 0
    for lbl, pat in EXCEPTION_PATTERNS:
        hits = pat.findall(norm)
        if hits:
            exc_labels.append(lbl)
            exc_occ += len(hits)

    disc_occ = len(DISCRETION_RE.findall(norm))

    # Score composite (0-100) : combine diversité des standards, intensité et densité (normalisée sur la longueur)
    # Évite qu'un article-fleuve de 8 000 mots domine uniquement par sa taille.
    norm_factor = min(1.0, 260.0 / max(120.0, float(word_count)))
    # On garde 65 % de poids sur l'intensité absolue (plafonnée) + 35 % sur la densité
    raw_abs = (
        min(6, len(fuzzy_labels)) * 7.5
        + min(10, fuzzy_occ) * 2.0
        + min(6, exc_occ) * 3.5
        + min(5, disc_occ) * 2.0
        + min(10, out_refs) * 1.2
    )
    density_per_1k = ((fuzzy_occ * 3.0 + exc_occ * 1.8 + disc_occ * 1.0) / word_count) * 1000.0
    raw_dens = min(35.0, density_per_1k * 1.1)

    score = int(round(min(100.0, raw_abs * (0.65 + 0.35 * norm_factor) + raw_dens * 0.45)))
    return {
        "score": score,
        "word_count": word_count,
        "fuzzy_distinct": len(fuzzy_labels),
        "fuzzy_occ": fuzzy_occ,
        "fuzzy_labels": fuzzy_labels[:6],
        "exc_occ": exc_occ,
        "exc_labels": exc_labels,
        "disc_occ": disc_occ,
        "out_refs": out_refs,
    }


def analyze_axioms_in_memory(
    *,
    vigueur_articles: list[dict],
    juri_by_code: dict[str, dict[str, dict[str, int]]] | None = None,
) -> dict:
    """
    Exécute les 3 axes (Indétermination × Jurisprudence, Axiomes Racines & Définitions Inter-Codes,
    Contradictions Verticales) en mémoire sur les articles VIGUEUR.
    """
    juri_by_code = juri_by_code or {}
    all_slugs = {a["code_slug"] for a in vigueur_articles}
    pattern_tuple, alias_to_slug = build_code_alias_matcher(all_slugs)
    forward_pat, reverse_pat, code_tail_pat = pattern_tuple

    # Index rapide (slug, norm_num) -> article
    art_by_key: dict[tuple[str, str], dict] = {}
    nums_by_code: dict[str, set[str]] = defaultdict(set)
    for a in vigueur_articles:
        k = (a["code_slug"], a["norm_num"])
        art_by_key[k] = a
        nums_by_code[a["code_slug"]].add(a["norm_num"])

    prefixed_codes = {
        sl
        for sl, nums in nums_by_code.items()
        if nums and sum(1 for x in nums if re.match(r"^(?:LO|L|R|D|A)\d", x)) / len(nums) > 0.70
    }

    # -------------------------------------------------------------------------
    # PASSE 1 : Graphe de citations LEGI (in_degree, out_degree, dérogations)
    # -------------------------------------------------------------------------
    intra_in: Counter[tuple[str, str]] = Counter()
    cross_in: Counter[tuple[str, str]] = Counter()
    out_degree: Counter[tuple[str, str]] = Counter()
    derogation_edges: list[dict] = []

    for art in vigueur_articles:
        src_slug = art["code_slug"]
        src_num = art["norm_num"]
        src_key = (src_slug, src_num)
        text = art["text"]
        if not text:
            continue
        norm_text = strip_accents_lower(text)
        targets: set[tuple[str, str]] = set()

        # 1a. Citations explicites même code
        for m in _SAME_CODE_RE.finditer(norm_text):
            chunk = m.group("arts")
            if _NON_LIST_WORD_RE.search(chunk):
                continue
            for n in _extract_nums_from_chunk(chunk):
                if (src_slug, n) in art_by_key and (src_slug, n) != src_key:
                    targets.add((src_slug, n))

        # 1b. Citations implicites préfixées (dans les codes préfixés)
        if src_slug in prefixed_codes:
            for m in _IMPLICIT_PREFIXED_RE.finditer(norm_text):
                after = norm_text[m.end() : m.end() + 70]
                if _OTHER_TEXT_AFTER_RE.match(after):
                    continue
                n = normalize_art_num(m.group("num"))
                if n and (src_slug, n) in art_by_key and (src_slug, n) != src_key:
                    targets.add((src_slug, n))

        # 1c. Citations inter-codes (forward & reverse, mêmes noms de groupes que audit_jurisprudence)
        for m in forward_pat.finditer(norm_text):
            tgt_slug = alias_to_slug.get(m.group("f_code"))
            if not tgt_slug:
                continue
            chunk = m.group("f_arts")
            if _NON_LIST_WORD_RE.search(chunk):
                continue
            for n in _extract_nums_from_chunk(chunk):
                if (tgt_slug, n) in art_by_key and (tgt_slug, n) != src_key:
                    targets.add((tgt_slug, n))

        if "notamment" in norm_text:
            for m in reverse_pat.finditer(norm_text):
                pref = norm_text[max(0, m.start() - 120) : m.start()]
                cm = code_tail_pat.search(pref)
                if not cm:
                    continue
                tgt_slug = alias_to_slug.get(cm.group("r_code"))
                if not tgt_slug:
                    continue
                chunk = m.group("r_arts")
                if _NON_LIST_WORD_RE.search(chunk):
                    continue
                for n in _extract_nums_from_chunk(chunk):
                    if (tgt_slug, n) in art_by_key and (tgt_slug, n) != src_key:
                        targets.add((tgt_slug, n))

        out_degree[src_key] = len(targets)
        for tk in targets:
            if tk[0] == src_slug:
                intra_in[tk] += 1
            else:
                cross_in[tk] += 1

        # 1d. Détection des dérogations explicites ("par dérogation à l'article...", "nonobstant...")
        if "derogation" in norm_text or "nonobstant" in norm_text or "ne s'applique" in norm_text:
            seen_derog_tgts: set[tuple[str, str]] = set()
            for dm in _DEROG_CITE_RE.finditer(norm_text):
                chunk = dm.group("arts")
                # Vérifier si un autre code est nommé juste dans/après chunk
                tgt_slug = src_slug
                chunk_low = chunk.lower()
                if "du code" in chunk_low:
                    matched_sl = None
                    for alias, sl in alias_to_slug.items():
                        if alias in chunk_low:
                            matched_sl = sl
                            break
                    if not matched_sl:
                        continue
                    tgt_slug = matched_sl
                elif "de la loi" in chunk_low or "du decret" in chunk_low or "de l'ordonnance" in chunk_low or "du reglement" in chunk_low:
                    continue
                if _NON_LIST_WORD_RE.search(chunk.split("du present")[0].split("du code")[0]):
                    continue
                for n in _extract_nums_from_chunk(chunk.split("du present")[0].split("du code")[0]):
                    tk = (tgt_slug, n)
                    if tk in art_by_key and tk != src_key and tk not in seen_derog_tgts:
                        seen_derog_tgts.add(tk)
                        derogation_edges.append({
                            "src_key": src_key,
                            "tgt_key": tk,
                            "verb": dm.group("verb").strip(),
                            "snippet": text[max(0, dm.start() - 40) : min(len(text), dm.end() + 120)].strip(),
                        })

    # -------------------------------------------------------------------------
    # PASSE 2 : Axe 1 (Indétermination × Jurisprudence), Axe 2 (Axiomes & Défs), Axe 3 (C1, C2)
    # -------------------------------------------------------------------------
    # Buckets empiriques de corrélation Indétermination vs Contentieux réel
    bucket_specs = [
        ("0 (déterminé)", 0, 0),
        ("1–14 (faible)", 1, 14),
        ("15–29 (modéré)", 15, 29),
        ("30–44 (élevé)", 30, 44),
        ("45–59 (très élevé)", 45, 59),
        ("60+ (extrême)", 60, 100),
    ]
    bucket_stats = {
        lbl: {"articles": 0, "litigated": 0, "juri_total_sum": 0, "constit_sum": 0}
        for lbl, _, _ in bucket_specs
    }

    code_amb_stats: dict[str, dict] = defaultdict(
        lambda: {"articles": 0, "score_sum": 0, "high_amb": 0, "litigated_high": 0}
    )

    litigation_factories: list[dict] = []
    interpretation_bombs: list[dict] = []
    root_axiom_candidates: list[dict] = []
    defs_by_concept: dict[str, list[dict]] = defaultdict(list)

    c1_incomp_neg: list[dict] = []
    c2_sanctions_auto: list[dict] = []

    for art in vigueur_articles:
        slug = art["code_slug"]
        norm_num = art["norm_num"]
        key = (slug, norm_num)
        text = art["text"]
        if not text:
            continue
        norm_text = strip_accents_lower(text)
        sec_path = art.get("section_path", "")
        is_annexe = "annexe" in slug or art["num"].lower().startswith("annexe")
        is_leg = is_legislative_article(norm_num, slug, prefixed_codes)

        # Jurisprudence réelle sur cet article
        jinfo = juri_by_code.get(slug, {}).get(norm_num, {})
        j_admin = int(jinfo.get("admin", 0))
        j_cass = int(jinfo.get("cass", 0))
        j_constit = int(jinfo.get("constit", 0))
        j_total = j_admin + j_cass + j_constit

        # --- AXE 1 : Indétermination ---
        amb = score_article_ambiguity(art, out_degree[key])
        sc = amb["score"]

        for lbl, lo, hi in bucket_specs:
            if lo <= sc <= hi:
                bs = bucket_stats[lbl]
                bs["articles"] += 1
                if j_total > 0:
                    bs["litigated"] += 1
                bs["juri_total_sum"] += j_total
                bs["constit_sum"] += j_constit
                break

        cs = code_amb_stats[slug]
        cs["articles"] += 1
        cs["score_sum"] += sc
        if sc >= 35:
            cs["high_amb"] += 1
            if j_total > 0:
                cs["litigated_high"] += 1

        if not is_annexe and sc >= 25 and j_total >= 3 and amb["fuzzy_distinct"] >= 1:
            priority = round(sc * math.log2(1.0 + j_total), 2)
            litigation_factories.append({
                "code_slug": slug,
                "art_id": art["art_id"],
                "art_num": art["num"],
                "date_debut": art.get("date_debut", ""),
                "ambiguity_score": sc,
                "fuzzy_labels": amb["fuzzy_labels"],
                "fuzzy_occ": amb["fuzzy_occ"],
                "exc_occ": amb["exc_occ"],
                "disc_occ": amb["disc_occ"],
                "out_refs": amb["out_refs"],
                "juri_admin": j_admin,
                "juri_cass": j_cass,
                "juri_constit": j_constit,
                "juri_total": j_total,
                "priority": priority,
                "snippet": text[:280],
            })
        elif (
            not is_annexe
            and sc >= 34
            and j_total == 0
            and amb["fuzzy_distinct"] >= 2
            and amb["exc_occ"] >= 1
            and amb["word_count"] <= 900
        ):
            interpretation_bombs.append({
                "code_slug": slug,
                "art_id": art["art_id"],
                "art_num": art["num"],
                "date_debut": art.get("date_debut", ""),
                "ambiguity_score": sc,
                "fuzzy_labels": amb["fuzzy_labels"],
                "fuzzy_occ": amb["fuzzy_occ"],
                "exc_occ": amb["exc_occ"],
                "disc_occ": amb["disc_occ"],
                "out_refs": amb["out_refs"],
                "word_count": amb["word_count"],
                "snippet": text[:280],
            })

        # --- AXE 2A : Axiomes Racines ---
        in_tot = intra_in[key] + cross_in[key]
        in_weighted = intra_in[key] + 2 * cross_in[key]
        out_c = out_degree[key]
        is_prelim = bool(_PRINCIPLE_SECTION_RE.search(strip_accents_lower(sec_path))) or bool(_ROOT_NUM_RE.match(norm_num))
        has_princ_txt = bool(_PRINCIPLE_TEXT_RE.search(norm_text))

        if is_leg and not is_annexe and (in_tot >= 8 or (is_prelim and (in_tot >= 3 or has_princ_txt))):
            root_ratio = in_weighted / (1.0 + 0.6 * out_c)
            axiom_score = round(
                math.log2(1.0 + in_weighted) * 14.0
                + min(30.0, root_ratio * 2.2)
                + (12.0 if is_prelim else 0.0)
                + (10.0 if has_princ_txt else 0.0)
                + math.log2(1.0 + j_total) * 4.5,
                2,
            )
            root_axiom_candidates.append({
                "key": key,
                "code_slug": slug,
                "art_id": art["art_id"],
                "art_num": art["num"],
                "norm_num": norm_num,
                "section_path": sec_path[:160],
                "intra_in": intra_in[key],
                "cross_in": cross_in[key],
                "in_total": in_tot,
                "out_degree": out_c,
                "root_ratio": round(root_ratio, 2),
                "juri_total": j_total,
                "juri_constit": j_constit,
                "is_prelim": is_prelim,
                "has_principle_text": has_princ_txt,
                "axiom_score": axiom_score,
                "snippet": text[:280],
            })

        # --- AXE 2B : Définitions légales ---
        for d in extract_legal_definitions(art):
            defs_by_concept[d["concept_key"]].append(d)

        # --- AXE 3 — C1 : Incompétence négative (Art. 34 Const.) ---
        if (
            is_leg
            and not is_annexe
            and 60 <= len(text) <= 420
            and not _C1_BOILERPLATE_RE.search(norm_text)
            and not _C1_FRAMING_RE.search(norm_text)
            and out_c == 0
        ):
            # Exiger que la matière substantielle et la délégation au décret soient dans la même phrase
            for sent_norm in re.split(r"(?<=[.;])\s+", norm_text):
                if _C1_DECRET_DELEG_RE.search(sent_norm) and _C1_SUBSTANTIVE_MATTER_RE.search(sent_norm):
                    m_mat = _C1_SUBSTANTIVE_MATTER_RE.search(sent_norm)
                    c1_incomp_neg.append({
                        "axiom": "C1_INCOMPETENCE_NEGATIVE",
                        "axiom_ref": "Art. 34 Const. — Incompétence négative du législateur",
                        "code_slug": slug,
                        "art_id": art["art_id"],
                        "art_num": art["num"],
                        "date_debut": art.get("date_debut", ""),
                        "matter": m_mat.group(0) if m_mat else "",
                        "juri_total": j_total,
                        "juri_constit": j_constit,
                        "snippet": text,
                    })
                    break

        # --- AXE 3 — C2 : Sanctions / déchéances automatiques (Art. 8 DDHC) ---
        if not is_annexe and not _C2_MODULATION_RE.search(norm_text):
            m_eff = _C2_EFFECT_RE.search(norm_text)
            if m_eff:
                c2_sanctions_auto.append({
                    "axiom": "C2_SANCTION_AUTOMATIQUE",
                    "axiom_ref": "Art. 8 DDHC — Individualisation et nécessité des peines",
                    "code_slug": slug,
                    "art_id": art["art_id"],
                    "art_num": art["num"],
                    "date_debut": art.get("date_debut", ""),
                    "trigger": m_eff.group("trigger"),
                    "sanction": m_eff.group("sanction"),
                    "juri_total": j_total,
                    "juri_constit": j_constit,
                    "snippet": text[max(0, m_eff.start() - 100) : min(len(text), m_eff.end() + 180)].strip(),
                })

    # -------------------------------------------------------------------------
    # PASSE 3 : Agrégation Axe 2B (Définitions polymorphes inter-codes)
    # -------------------------------------------------------------------------
    polymorphic_concepts: list[dict] = []
    for concept_key, defs in defs_by_concept.items():
        # Garder 1 définition la plus représentative par code (la plus riche en texte / L. en priorité)
        by_code_best: dict[str, dict] = {}
        for d in defs:
            sl = d["code_slug"]
            prev = by_code_best.get(sl)
            d_rank = (0 if is_regulatory_num(d["norm_num"]) else 1, len(d["snippet"]))
            if prev is None or d_rank > (0 if is_regulatory_num(prev["norm_num"]) else 1, len(prev["snippet"])):
                by_code_best[sl] = d
        if len(by_code_best) < 2:
            continue

        code_defs = sorted(by_code_best.values(), key=lambda x: x["code_slug"])
        # Calcul de la divergence lexicale moyenne entre paires de codes différents
        pair_divs: list[float] = []
        for i in range(len(code_defs)):
            for j in range(i + 1, len(code_defs)):
                t1, t2 = code_defs[i]["tokens"], code_defs[j]["tokens"]
                union = t1 | t2
                if not union:
                    continue
                jacc = len(t1 & t2) / len(union)
                pair_divs.append(1.0 - jacc)
        avg_div = round(sum(pair_divs) / len(pair_divs), 3) if pair_divs else 0.0

        # Détecter des seuils numériques divergents entre codes
        all_thr_by_code = {d["code_slug"]: d["thresholds"] for d in code_defs if d["thresholds"]}
        distinct_thr_sets = {tuple(v) for v in all_thr_by_code.values()}
        has_threshold_conflict = len(all_thr_by_code) >= 2 and len(distinct_thr_sets) >= 2

        # Écarter les simples copier-coller strictement identiques (divergence < 0.25 sans conflit de seuil)
        if avg_div < 0.25 and not has_threshold_conflict:
            continue

        polymorphic_concepts.append({
            "concept": concept_key,
            "nb_codes": len(code_defs),
            "avg_divergence": avg_div,
            "has_threshold_conflict": has_threshold_conflict,
            "definitions": [
                {
                    "code_slug": d["code_slug"],
                    "art_id": d["art_id"],
                    "art_num": d["art_num"],
                    "thresholds": d["thresholds"],
                    "snippet": d["snippet"],
                }
                for d in code_defs
            ],
        })

    polymorphic_concepts.sort(
        key=lambda x: (1 if x["has_threshold_conflict"] else 0, x["nb_codes"], x["avg_divergence"]),
        reverse=True,
    )

    # -------------------------------------------------------------------------
    # PASSE 4 : Axe 3 — C3 (Dérogations R./D./A. -> L. sans habilitation) & C4 (Érosion des axiomes)
    # -------------------------------------------------------------------------
    root_axiom_candidates.sort(key=lambda x: x["axiom_score"], reverse=True)
    # Garder le Top 200 national + Top 3 par code comme ensemble d'axiomes racines reconnus
    root_keys: set[tuple[str, str]] = {x["key"] for x in root_axiom_candidates[:200]}
    per_code_count: Counter[str] = Counter()
    for x in root_axiom_candidates:
        if per_code_count[x["code_slug"]] < 3:
            root_keys.add(x["key"])
            per_code_count[x["code_slug"]] += 1

    c3_reg_derog_loi: list[dict] = []
    c4_axiom_erosion_edges: list[dict] = []
    erosion_by_axiom: Counter[tuple[str, str]] = Counter()

    for edge in derogation_edges:
        src_art = art_by_key[edge["src_key"]]
        tgt_art = art_by_key[edge["tgt_key"]]
        src_slug, src_num = edge["src_key"]
        tgt_slug, tgt_num = edge["tgt_key"]

        # C3 : R./D./A. dérogeant à un article L. sans habilitation réglementaire dans le L.
        # Exclut L. 231-1 CRPA (habilité globalement par L. 231-4/L. 231-6 CRPA) et les R./D. citant
        # explicitement une habilitation législative "en application de l'article L." dans le même extrait.
        if (
            is_regulatory_num(src_num)
            and is_legislative_article(tgt_num, tgt_slug, prefixed_codes)
            and "annexe" not in src_slug
            and (tgt_slug, tgt_num) != ("code_crpa", "L231-1")
            and "en application de l'article l" not in strip_accents_lower(edge["snippet"])
            and "celles mentionnees" not in strip_accents_lower(edge["snippet"])
        ):
            tgt_norm = strip_accents_lower(tgt_art["text"])
            if not _L_HABILITATION_RE.search(tgt_norm):
                c3_reg_derog_loi.append({
                    "axiom": "C3_DEROGATION_REGLEMENTAIRE_LOI",
                    "axiom_ref": "Hiérarchie des normes (Art. 21 / 34 Const.) — Dérogation réglementaire sans habilitation dans l'article L.",
                    "src_code": src_slug,
                    "src_id": src_art["art_id"],
                    "src_num": src_art["num"],
                    "tgt_code": tgt_slug,
                    "tgt_id": tgt_art["art_id"],
                    "tgt_num": tgt_art["num"],
                    "verb": edge["verb"],
                    "src_snippet": edge["snippet"],
                    "tgt_snippet": tgt_art["text"][:280],
                })

        # C4 : Érosion explicite d'un axiome racine
        if edge["tgt_key"] in root_keys:
            erosion_by_axiom[edge["tgt_key"]] += 1
            c4_axiom_erosion_edges.append({
                "axiom": "C4_EROSION_PRINCIPE_DIRECTEUR",
                "axiom_ref": "Dérogation explicite à un article fondateur / axiome racine",
                "src_code": src_slug,
                "src_id": src_art["art_id"],
                "src_num": src_art["num"],
                "tgt_code": tgt_slug,
                "tgt_id": tgt_art["art_id"],
                "tgt_num": tgt_art["num"],
                "verb": edge["verb"],
                "snippet": edge["snippet"],
            })

    # Enrichir les axiomes racines avec leur compteur d'érosion (nb de dérogations explicites)
    for ax in root_axiom_candidates:
        ax["derogations_count"] = erosion_by_axiom.get(ax["key"], 0)
        del ax["key"]

    # Tri final des listes
    litigation_factories.sort(key=lambda x: x["priority"], reverse=True)
    interpretation_bombs.sort(
        key=lambda x: (x["ambiguity_score"], len(x["fuzzy_labels"]), x["exc_occ"], x["date_debut"]),
        reverse=True,
    )
    c1_incomp_neg.sort(key=lambda x: (x["juri_constit"], x["juri_total"], x["date_debut"]), reverse=True)
    c2_sanctions_auto.sort(key=lambda x: (x["juri_constit"], x["juri_total"], x["date_debut"]), reverse=True)

    # Agrégation des buckets empiriques Axe 1
    empirical_buckets = []
    for lbl, _, _ in bucket_specs:
        bs = bucket_stats[lbl]
        n = bs["articles"]
        empirical_buckets.append({
            "bucket": lbl,
            "articles": n,
            "litigated": bs["litigated"],
            "litigated_pct": round((bs["litigated"] / n) * 100.0, 2) if n else 0.0,
            "mean_juri": round(bs["juri_total_sum"] / n, 3) if n else 0.0,
            "constit_total": bs["constit_sum"],
        })

    ambiguity_by_code = []
    for sl, cs in code_amb_stats.items():
        n = cs["articles"]
        if n < 30:
            continue
        ambiguity_by_code.append({
            "code_slug": sl,
            "articles": n,
            "mean_score": round(cs["score_sum"] / n, 2),
            "high_amb_count": cs["high_amb"],
            "high_amb_pct": round((cs["high_amb"] / n) * 100.0, 2),
            "litigated_high": cs["litigated_high"],
        })
    ambiguity_by_code.sort(key=lambda x: x["high_amb_pct"], reverse=True)

    # Top axiomes les plus "érodés" par des dérogations
    most_eroded_axioms = sorted(
        [a for a in root_axiom_candidates if a["derogations_count"] >= 2],
        key=lambda x: (x["derogations_count"], x["in_total"]),
        reverse=True,
    )[:60]

    return {
        "summary": {
            "codes_scanned": len(all_slugs),
            "vigueur_articles_scanned": len(vigueur_articles),
            "axe1_litigation_factories": len(litigation_factories),
            "axe1_interpretation_bombs": len(interpretation_bombs),
            "axe2_root_axioms_identified": len(root_axiom_candidates),
            "axe2_legal_definitions_extracted": sum(len(v) for v in defs_by_concept.values()),
            "axe2_polymorphic_concepts": len(polymorphic_concepts),
            "axe2_threshold_conflict_concepts": sum(1 for x in polymorphic_concepts if x["has_threshold_conflict"]),
            "axe3_c1_incompetence_negative": len(c1_incomp_neg),
            "axe3_c2_sanctions_automatiques": len(c2_sanctions_auto),
            "axe3_c3_derog_reglementaire_loi": len(c3_reg_derog_loi),
            "axe3_c4_erosion_axiomes_edges": len(c4_axiom_erosion_edges),
        },
        "axe1": {
            "empirical_buckets": empirical_buckets,
            "ambiguity_by_code": ambiguity_by_code[:30],
            "litigation_factories": litigation_factories[:200],
            "interpretation_bombs": interpretation_bombs[:200],
        },
        "axe2": {
            "root_axioms_top": root_axiom_candidates[:200],
            "most_eroded_axioms": most_eroded_axioms,
            "polymorphic_concepts": polymorphic_concepts[:200],
        },
        "axe3": {
            "c1_incompetence_negative": c1_incomp_neg[:250],
            "c2_sanctions_automatiques": c2_sanctions_auto[:250],
            "c3_derog_reglementaire_loi": c3_reg_derog_loi[:250],
            "c4_erosion_axiomes_edges": c4_axiom_erosion_edges[:300],
        },
    }


def scan_legi_for_axioms(
    tar_path: Path,
    juri_path: Path | None = None,
    cache_path: Path | None = None,
) -> dict:
    """Passe streaming unique sur l'archive LEGI DILA (+ cache JSON local) + croisement jurisprudence."""
    lid_to_slug = {meta["legitext_id"]: slug for slug, meta in CODES.items()}
    vigueur_articles: list[dict] = []

    juri_by_code: dict[str, dict[str, dict[str, int]]] = {}
    if juri_path and juri_path.exists():
        jdata = json.loads(juri_path.read_text(encoding="utf-8"))
        juri_by_code = jdata.get("by_code", {})
        print(f"[AXIOMS] Index jurisprudentiel chargé : {jdata.get('total_unique_articles_cited', 0):,} articles cités", flush=True)

    if cache_path and cache_path.exists():
        print(f"[AXIOMS] Chargement instantané depuis le cache {cache_path.name}...", flush=True)
        vigueur_articles = json.loads(cache_path.read_text(encoding="utf-8"))
        print(f"[AXIOMS] {len(vigueur_articles):,} articles VIGUEUR chargés depuis le cache. Lancement des 3 axes...", flush=True)
        return analyze_axioms_in_memory(vigueur_articles=vigueur_articles, juri_by_code=juri_by_code)

    scanned = 0
    with tarfile.open(tar_path, "r|gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = member.name
            if not (name.endswith(".xml") and "LEGIARTI" in name and "code_en_vigueur" in name):
                continue
            f = tar.extractfile(member)
            if f is None:
                continue
            raw = f.read()
            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                continue

            texte_el = root.find(".//CONTEXTE/TEXTE")
            if texte_el is None:
                continue
            slug = lid_to_slug.get(texte_el.attrib.get("cid", ""))
            if not slug:
                continue

            etat = (root.findtext(".//META_ARTICLE/ETAT") or "").strip().upper()
            if etat != "VIGUEUR":
                continue
            num_raw = (root.findtext(".//META_ARTICLE/NUM") or "").strip()
            norm_num = normalize_art_num(num_raw)
            if not norm_num:
                continue

            scanned += 1
            if scanned % 40_000 == 0:
                print(f"  [AXIOMS] {scanned:,} articles VIGUEUR chargés...", flush=True)

            art_id = (root.findtext(".//META_COMMUN/ID") or "").strip()
            date_debut = (root.findtext(".//META_ARTICLE/DATE_DEBUT") or "").strip()

            # Chemin hiérarchique Livre / Titre / Chapitre depuis <CONTEXTE>
            tms = [
                " ".join((el.text or "").split())
                for el in texte_el.findall(".//TITRE_TM")
                if el.text and el.text.strip()
            ]
            section_path = " > ".join(tms)

            cont_el = root.find(".//BLOC_TEXTUEL/CONTENU")
            if cont_el is not None:
                raw_inner = ET.tostring(cont_el, encoding="unicode")
                chunks = re.split(r"</p>|<br\s*/?>", raw_inner, flags=re.IGNORECASE)
                paragraphs = [
                    " ".join(html.unescape(_TAG_RE.sub(" ", c)).split())
                    for c in chunks
                ]
                paragraphs = [p for p in paragraphs if p]
                text = " ".join(paragraphs)
            else:
                paragraphs = []
                text = ""

            vigueur_articles.append({
                "code_slug": slug,
                "art_id": art_id,
                "num": num_raw,
                "norm_num": norm_num,
                "date_debut": date_debut,
                "section_path": section_path,
                "text": text,
                "paragraphs": paragraphs,
            })

    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(vigueur_articles, ensure_ascii=False), encoding="utf-8")
        print(f"[AXIOMS] Cache VIGUEUR sauvegardé -> {cache_path}", flush=True)

    print(f"[AXIOMS] {len(vigueur_articles):,} articles VIGUEUR chargés. Lancement des 3 axes...", flush=True)
    return analyze_axioms_in_memory(vigueur_articles=vigueur_articles, juri_by_code=juri_by_code)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Étage 3 V4 — Axiomes racines, indétermination & contradictions verticales (0 €)."
    )
    parser.add_argument(
        "--tar",
        type=Path,
        default=PROJECT_ROOT / "extracted" / "Freemium_legi_global_20261108-140000.tar.gz",
    )
    parser.add_argument(
        "--juri",
        type=Path,
        default=PROJECT_ROOT / "db" / "jurisprudence_index.json",
    )
    parser.add_argument(
        "--cache",
        type=Path,
        default=PROJECT_ROOT / "db" / "legi_vigueur_cache.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "db" / "legi_axioms_report.json",
    )
    args = parser.parse_args(argv)

    res = scan_legi_for_axioms(args.tar, juri_path=args.juri, cache_path=args.cache)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    s = res["summary"]
    print("\n================ ÉTAGE 3 — AXIOMES & INDÉTERMINATION (0 €) ================")
    print(f"  Codes / Articles VIGUEUR                         : {s['codes_scanned']} / {s['vigueur_articles_scanned']:,}")
    print(f"  [Axe 1] Usines à contentieux (flous × jugés)     : {s['axe1_litigation_factories']:,}")
    print(f"  [Axe 1] Bombes à interprétation (flous, 0 juge)  : {s['axe1_interpretation_bombs']:,}")
    print(f"  [Axe 2] Axiomes racines identifiés               : {s['axe2_root_axioms_identified']:,}")
    print(f"  [Axe 2] Définitions légales extraites            : {s['axe2_legal_definitions_extracted']:,}")
    print(f"  [Axe 2] Concepts polymorphes inter-codes         : {s['axe2_polymorphic_concepts']:,} (dont {s['axe2_threshold_conflict_concepts']} avec seuils divergents)")
    print(f"  [Axe 3] C1 Incompétence négative (Art. 34)       : {s['axe3_c1_incompetence_negative']:,}")
    print(f"  [Axe 3] C2 Sanctions automatiques (Art. 8 DDHC)  : {s['axe3_c2_sanctions_automatiques']:,}")
    print(f"  [Axe 3] C3 Dérogations R./D./A. -> L. sans hab.  : {s['axe3_c3_derog_reglementaire_loi']:,}")
    print(f"  [Axe 3] C4 Dérogations aux axiomes racines       : {s['axe3_c4_erosion_axiomes_edges']:,}")
    print("\n  [Axe 1 — Corrélation empirique Indétermination → Contentieux réel]")
    for b in res["axe1"]["empirical_buckets"]:
        print(f"    {b['bucket']:20s} : {b['articles']:6,} art. | {b['litigated_pct']:5.2f} % jugés | moy. {b['mean_juri']:.3f} déc. | {b['constit_total']:4d} QPC/DC")
    print(f"\nRapport sauvegardé -> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
