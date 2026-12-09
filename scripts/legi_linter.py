#!/usr/bin/env python3
"""
Compilateur / Linter statique du droit français — 5 familles façon Lexifina (0 €, 100 % déterministe).

Analyse en une seule passe streaming l'archive officielle LEGI DILA (`Freemium_legi_global_*.tar.gz`)
et les décisions du Conseil constitutionnel (`Freemium_constit_global_*.tar.gz`) pour détecter
des anomalies objectives, apolitiques et vérifiables sur Légifrance :

  Famille `reference` (Renvois) :
    - DANGLING_REF_ABROGE     : article VIGUEUR citant un article ABROGÉ / PÉRIMÉ / TRANSFÉRÉ (hors historique).
    - ORPHAN_DECREE           : article R./D./A. VIGUEUR appliquant un article L. ABROGÉ.
    - SELF_REFERENCE          : article VIGUEUR se citant lui-même par son propre numéro.

  Famille `outdated` (Droit dépassé) :
    - DEFUNCT_INSTITUTION     : institutions/tribunaux officiellement supprimés (TGI, TI, ANPE, ASSEDIC,
                                DDASS, DRIRE, DIRECCTE, COB, CSA, HADOPI, RSI, CEE, ONCFS, Pôle emploi)
                                cités comme actifs dans un article VIGUEUR (hors contextes historiques).
    - ANACHRONISM_FRANCS      : montants encore exprimés en francs français (hors CFP/CFA/suisses/jours francs).
    - HELD_UNCONSTITUTIONAL   : article censuré (déclaré contraire à la Constitution) par le Conseil
                                constitutionnel (QPC/DC) encore VIGUEUR avec une date antérieure à la censure.

  Famille `numbering` (Numérotation) :
    - DUPLICATE_SUBDIVISION   : deux subdivisions identiques de premier niveau (ex. deux `II.-`) dans le même article.
    - SKIPPED_SUBDIVISION     : saut de numérotation interne (ex. `I.` puis `III.` sans `II.` ni mention d'abrogation).

  Famille `wording` (Coquilles mécaniques) :
    - DUPLICATE_WORD          : mot-outil doublé par inadvertance (`le le`, `de de`, `la la`, `et et`, `à à`...).
    - UNBALANCED_GUILLEMETS   : guillemets français `«` / `»` non équilibrés dans un article VIGUEUR.
    - THRESHOLD_GAP_BUG       : trou de seuil strict (`inférieur à X` et `supérieur à X` sans `égal`/`au moins`/`au plus`).
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import html
import json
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

ALIVE_STATES = {"VIGUEUR", "VIGUEUR_DIFF", "ABROGE_DIFF"}
DEAD_STATES = {"ABROGE", "PERIME", "TRANSFERE", "DISJOINT", "ANNULE"}

_TAG_RE = re.compile(r"<[^>]+>")

# Exclusions strictes : renvois délibérément historiques ou transitoires (pas des bugs !)
_HISTORICAL_CTX_RE = re.compile(
    r"(?:dans\s+sa\s+redaction|dans\s+leur\s+redaction|redaction\s+anterieure|redaction\s+resultant|"
    r"redaction\s+issue|redaction\s+en\s+vigueur|anciens?\s+articles?|abroge[es]?\s+par|abroge[es]?\s+au|"
    r"anterieurement\s+au|anterieur\s+au|en\s+vigueur\s+(?:au|avant|le)|jusqu'au|avant\s+le\s+\d|"
    r"devenus?\s+(?:l'|les\s+)?articles?|precedemment|codifie[es]?\s+a|a\s+compter\s+du\s+\d|"
    r"entree?\s+en\s+vigueur|anciennement|supprime[es]?\s+par|succede\s+a|remplace[es]?\s+par|"
    r"substitue[es]?\s+a|ex-|auparavant|dissous|dissoute|transfere[es]?\s+a)",
    re.IGNORECASE,
)

# Citations explicites "article(s) <arts> du présent code"
_SAFE_SEG = r"(?:[^.;:\n()]|(?<=\b[lrdan])\.|(?<=\blo)\.|(?<=\bal)\.|(?<=\bart)\.|(?<=\bpar)\.)"
_SAME_CODE_RE = re.compile(
    rf"\barticles?\s+(?P<arts>{_SAFE_SEG}{{1,110}}?)\s+du\s+present\s+code(?![a-z0-9])",
    re.IGNORECASE,
)
_NON_LIST_WORD_RE = re.compile(
    r"\b(?:est|sont|peut|peuvent|doit|doivent|fait|font|fixe|fixee|determine|prevu|prevue|mentionne|"
    r"applique|appliquent|ce|cette|ces|lorsque|quand|qui|que|dont|pour|par|sur|sous|dans|avec|sans)\b",
    re.IGNORECASE,
)

# Citations implicites d'articles préfixés dans le corps du texte (ex: "l'article L. 123-4")
_IMPLICIT_PREFIXED_RE = re.compile(
    r"\b(?:l'article|aux\s+articles?|de\s+l'article|des\s+articles?|a\s+l'article)\s+"
    r"(?P<num>(?:LO|L|R|D|A)\.?\s*\*?\s*\d{1,4}(?:-\d+)+)",
    re.IGNORECASE,
)
_OTHER_TEXT_AFTER_RE = re.compile(
    r"^\s*(?:,|et\s+[^.;]{1,60})?\s*(?:du\s+code|du\s+meme\s+code|de\s+la\s+loi|de\s+l'ordonnance|du\s+decret|"
    r"du\s+livre|du\s+traite|de\s+la\s+directive|du\s+reglement|du\s+cgi|du\s+lpf|du\s+cgct|du\s+cch)",
    re.IGNORECASE,
)

# --- Famille `outdated` : Francs & Institutions disparues ---
_FRANCS_RE = re.compile(
    r"\b(?P<amt>\d[\d\s.,]{0,14}\s*(?:millions?\s+de\s+|milliards?\s+de\s+|mille\s+)?(?:nouveaux\s+|anciens\s+)?francs?)\b"
    r"(?!\s*(?:cfa|cfp|suisses?|belges?|luxembourgeois|comoriens?|djiboutiens?|guineens?|rwandais|burundais|congolais|or\b|-))",
    re.IGNORECASE,
)
_FRANCS_EXCLUDE_RE = re.compile(
    r"(?:francs?\s+(?:cfp|cfa|suisse|belge|or)|nouvelle-caledonie|polynesie|wallis|futuna|"
    r"jours?\s+francs?|mois\s+francs?|delais?\s+francs?|heures?\s+franches?|ports?\s+francs?|"
    r"zones?\s+franches?|entrepots?\s+francs?|taux\s+de\s+conversion|1er\s+janvier\s+2002|"
    r"contre-valeur\s+en\s+euros?|converti[es]?\s+en\s+euros?|euro\b|euros\b)",
    re.IGNORECASE,
)

# Institutions françaises officiellement supprimées ou remplacées (clé, label, regex sur texte sans accent)
DEFUNCT_INSTITUTIONS: list[tuple[str, str, re.Pattern]] = [
    ("TGI", "Tribunal de grande instance (remplacé par le Tribunal judiciaire en 2020)",
     re.compile(r"\b(?:tribunal|tribunaux)\s+de\s+grande\s+instance\b", re.IGNORECASE)),
    ("TI", "Tribunal d'instance (remplacé par le Tribunal judiciaire en 2020)",
     re.compile(r"\b(?:tribunal|tribunaux)\s+d'instance\b(?!\s+de\s+noumea|\s+de\s+papeete|\s+de\s+mata)", re.IGNORECASE)),
    ("ANPE", "ANPE — Agence nationale pour l'emploi (supprimée en 2008)",
     re.compile(r"\b(?:agence\s+nationale\s+pour\s+l'emploi|anpe)\b", re.IGNORECASE)),
    ("ASSEDIC", "ASSEDIC (supprimées en 2008)",
     re.compile(r"\bassedic\b", re.IGNORECASE)),
    ("DDASS", "DDASS (supprimée en 2010)",
     re.compile(r"\b(?:ddass|direction\s+departementale\s+des\s+affaires\s+sanitaires\s+et\s+sociales)\b", re.IGNORECASE)),
    ("DRIRE", "DRIRE (supprimée en 2010)",
     re.compile(r"\b(?:drire|direction\s+regionale\s+de\s+l'industrie,\s+de\s+la\s+recherche\s+et\s+de\s+l'environnement)\b", re.IGNORECASE)),
    ("DIRECCTE", "DIRECCTE (remplacée par la DREETS en 2021)",
     re.compile(r"\b(?:direccte|direction\s+regionale\s+des\s+entreprises,\s+de\s+la\s+concurrence,\s+de\s+la\s+consommation,\s+du\s+travail\s+et\s+de\s+l'emploi)\b", re.IGNORECASE)),
    ("COB", "Commission des opérations de bourse (devenue AMF en 2003)",
     re.compile(r"\bcommission\s+des\s+operations\s+de\s+bourse\b", re.IGNORECASE)),
    ("CSA", "Conseil supérieur de l'audiovisuel (fusionné dans l'ARCOM en 2022)",
     re.compile(r"\bconseil\s+superieur\s+de\s+l'audiovisuel\b", re.IGNORECASE)),
    ("HADOPI", "HADOPI (fusionnée dans l'ARCOM en 2022)",
     re.compile(r"\b(?:hadopi|haute\s+autorite\s+pour\s+la\s+diffusion\s+des\s+oeuvres\s+et\s+la\s+protection\s+des\s+droits\s+sur\s+internet)\b", re.IGNORECASE)),
    ("RSI", "Régime social des indépendants (supprimé en 2018)",
     re.compile(r"\bregime\s+social\s+des\s+independants\b", re.IGNORECASE)),
    ("CEE", "Communauté économique européenne (disparue depuis 1993/2009)",
     re.compile(r"\bcommunaute\s+economique\s+europeenne\b", re.IGNORECASE)),
    ("ONCFS", "Office national de la chasse et de la faune sauvage (fusionné dans l'OFB en 2020)",
     re.compile(r"\b(?:oncfs|office\s+national\s+de\s+la\s+chasse\s+et\s+de\s+la\s+faune\s+sauvage)\b", re.IGNORECASE)),
    ("POLE_EMPLOI", "Pôle emploi (remplacé par France Travail en 2024)",
     re.compile(r"\bpole\s+emploi\b", re.IGNORECASE)),
]

# --- Famille `numbering` : Doublons et sauts de subdivisions romaines de 1er niveau ---
_ROMAN_ORDER = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"]
_ROMAN_IDX = {r: i for i, r in enumerate(_ROMAN_ORDER)}
_ROMAN_HEAD_RE = re.compile(r"^\s*(X|IX|VIII|VII|VI|IV|V|III|II|I)\s*\.\s*[-–—]")
_ABROGE_MENTION_RE = re.compile(r"\b(?:abrog[eé]|supprim[eé]|p[eé]rim[eé]|disjoint)\b", re.IGNORECASE)

# --- Famille `wording` : Mots doublés, guillemets déséquilibrés, trous de seuils ---
_DUP_WORD_RE = re.compile(
    r"\b(le|la|les|de|des|du|un|une|au|aux|en|et|ou|par|pour|sur|avec|sans|dans|qui|que|est|sont|peut|peuvent)\s+\1\b",
    re.IGNORECASE,
)
_STRICT_LT_RE = re.compile(
    r"\b(?:strictement\s+)?inf[eé]rieur[es]?\s+[aà]\s+(\d[\d\s]{0,10})\s*(euros?|%|salari[eé]s?|habitants?|jours?|mois|ans?|m²|m2)\b",
    re.IGNORECASE,
)
_STRICT_GT_RE = re.compile(
    r"\b(?:strictement\s+)?sup[eé]rieur[es]?\s+[aà]\s+(\d[\d\s]{0,10})\s*(euros?|%|salari[eé]s?|habitants?|jours?|mois|ans?|m²|m2)\b",
    re.IGNORECASE,
)
_INCLUSIVE_GUARD_RE = re.compile(
    r"\b(?:[eé]gal[es]?\s+[aà]|au\s+moins|au\s+plus|compris[es]?\s+entre|d'au\s+moins|d'au\s+plus)\b",
    re.IGNORECASE,
)

# --- Famille `outdated` (QPC) : Extraction des censures Conseil constitutionnel ---
_QPC_CENSURE_RE = re.compile(
    r"(?:est\s+d[eé]clar[eé]e?|sont\s+d[eé]clar[eé]e?s?)\s+contraires?\s+[aà]\s+la\s+constitution",
    re.IGNORECASE,
)
_DECIDE_SECTION_RE = re.compile(r"\bD[EÉ]CIDE\s*:(.*)$", re.DOTALL)


# --- Famille `reference` (subdivisions) : renvois cassés vers II/III/IV ou 1°/2°/3° abrogés ou inexistants ---
_SUB_ROMAN_ANY_RE = re.compile(
    r"(?:^|[\s.;:(\n])(X|IX|VIII|VII|VI|IV|V|III|II|I)(?:\s*(?:bis|ter|quater))?\s*(?:\.\s*[-–—]?|\s+[-–—]|\))"
)
_SUB_ROMAN_ABROGE_RE = re.compile(
    r"(?:^|[\s.;:(\n])(X|IX|VIII|VII|VI|IV|V|III|II|I)\s*\.?\s*[-–—]?\s*\(?\s*(?:abrog[eé]|supprim[eé]|disjoint|p[eé]rim[eé])",
    re.IGNORECASE,
)
_SUB_ITEM_ANY_RE = re.compile(r"\b(\d{1,2})\s*[°º]")
_SUB_ITEM_ABROGE_RE = re.compile(
    r"\b(\d{1,2})\s*[°º]\s*\(?\s*(?:abrog[eé]|supprim[eé]|disjoint|p[eé]rim[eé])",
    re.IGNORECASE,
)
_SUB_ART_NUM_PAT = r"(?P<num>(?:LO|L|R|D|A)\.?\s*\*?\s*\d{1,4}(?:-\d+)+(?:\s+(?:bis|ter|quater))?|\d{1,4}(?:-\d+)+)"
_SUB_REF_ROM_ART_RE = re.compile(rf"\b(?:au|du)\s+(?P<rom>X|IX|VIII|VII|VI|IV|V|III|II)\s+de\s+l'article\s+{_SUB_ART_NUM_PAT}")
_SUB_REF_ROM_SELF_RE = re.compile(r"\b(?:au|du)\s+(?P<rom>X|IX|VIII|VII|VI|IV|V|III|II)\s+du\s+present\s+article\b")
_SUB_REF_ITEM_ART_RE = re.compile(
    rf"\b(?:au|du)\s+(?P<item>\d{{1,2}})\s*[°º]\s+(?:du\s+(?:X|IX|VIII|VII|VI|IV|V|III|II|I)\s+)?de\s+l'article\s+{_SUB_ART_NUM_PAT}"
)
_SUB_REF_ITEM_SELF_RE = re.compile(
    r"\b(?:au|du)\s+(?P<item>\d{1,2})\s*[°º]\s+(?:du\s+(?:X|IX|VIII|VII|VI|IV|V|III|II|I)\s+)?du\s+present\s+article\b"
)


def detect_broken_subdivision_refs(
    vigueur_articles: list[dict],
    alias_to_slug: dict[str, str],
    prefixed_codes: set[str],
) -> tuple[list[dict], list[dict]]:
    """
    Détecte les renvois d'articles VIGUEUR vers une subdivision (II..X ou 1°..30°)
    d'un article lui-même VIGUEUR lorsque cette subdivision est explicitement marquée (Abrogé)
    ou n'existe plus du tout dans l'article cible (inspiré de lean-canadian-law).
    """
    sorted_aliases = sorted(alias_to_slug.keys(), key=len, reverse=True)
    code_tail_re = (
        re.compile(
            r"^\s*(?:du\s+present\s+code|(?P<alias>" + "|".join(re.escape(x) for x in sorted_aliases) + r"))(?![a-z0-9])",
            re.IGNORECASE,
        )
        if sorted_aliases
        else re.compile(r"^\s*du\s+present\s+code(?![a-z0-9])", re.IGNORECASE)
    )

    art_by_key: dict[tuple[str, str], dict] = {}
    struct_by_key: dict[tuple[str, str], dict] = {}
    for a in vigueur_articles:
        k = (a["code_slug"], a["norm_num"])
        art_by_key[k] = a
        txt = a.get("text") or ""
        paras = a.get("paragraphs") or ([txt] if txt else [])
        romans = set(_SUB_ROMAN_ANY_RE.findall(txt))
        for p in paras:
            rm = re.match(r"^\s*(X|IX|VIII|VII|VI|IV|V|III|II|I)\b", p)
            if rm:
                romans.add(rm.group(1))
        struct_by_key[k] = {
            "romans": romans,
            "romans_abroge": set(_SUB_ROMAN_ABROGE_RE.findall(txt)),
            "items": {int(x) for x in _SUB_ITEM_ANY_RE.findall(txt)},
            "items_abroge": {int(x) for x in _SUB_ITEM_ABROGE_RE.findall(txt)},
        }

    subdiv_abroge: list[dict] = []
    subdiv_missing: list[dict] = []
    seen: set[tuple[str, str, str, str, str]] = set()

    for a in vigueur_articles:
        txt = a.get("text") or ""
        if not txt or "annexe" in a["code_slug"] or a["num"].lower().startswith("annexe"):
            continue
        norm = strip_accents_lower(txt)
        if "article" not in norm:
            continue
        src_slug = a["code_slug"]
        src_key = (src_slug, a["norm_num"])

        # Texte sans accents conservant la casse (indispensable pour II/III/IV exacts)
        txt_noacc = (
            txt.replace("é", "e").replace("è", "e").replace("ê", "e").replace("à", "a")
            .replace("â", "a").replace("î", "i").replace("ï", "i").replace("ô", "o")
            .replace("û", "u").replace("ù", "u").replace("ç", "c").replace("É", "E")
        )

        def _ctx_ok(pos: int) -> bool:
            w = norm[max(0, pos - 80) : min(len(norm), pos + 110)]
            return not _HISTORICAL_CTX_RE.search(w)

        def _resolve(raw_num: str, end_pos: int) -> tuple[str, str] | None:
            tgt_num = normalize_art_num(raw_num)
            if not tgt_num:
                return None
            after_norm = norm[end_pos : end_pos + 95]
            cm = code_tail_re.match(after_norm)
            if cm:
                al = cm.groupdict().get("alias")
                tgt_slug = alias_to_slug[al.lower()] if al else src_slug
            else:
                if src_slug not in prefixed_codes or not re.match(r"^(?:LO|L|R|D|A)\d", tgt_num):
                    return None
                if _OTHER_TEXT_AFTER_RE.match(after_norm):
                    return None
                tgt_slug = src_slug
            tk = (tgt_slug, tgt_num)
            return tk if tk in struct_by_key else None

        def _rec(is_abroge: bool, tk: tuple[str, str], sub_lbl: str, pos: int, end: int) -> None:
            kind = "SUBDIV_ABROGEE" if is_abroge else "SUBDIV_INEXISTANTE"
            dk = (kind, a["art_id"], tk[0], tk[1], sub_lbl)
            if dk in seen:
                return
            seen.add(dk)
            tgt = art_by_key[tk]
            tgt_head = strip_accents_lower(tgt["text"][:180])
            if "est ainsi modifie" in tgt_head or "est remplace par" in tgt_head or "est complete par" in tgt_head:
                return
            row = {
                "kind": kind,
                "src_code": src_slug,
                "src_art_id": a["art_id"],
                "src_art_num": a["num"],
                "tgt_code": tk[0],
                "tgt_art_id": tgt["art_id"],
                "tgt_art_num": tgt["num"],
                "subdiv": sub_lbl,
                "same_code": src_slug == tk[0],
                "snippet": txt[max(0, pos - 45) : min(len(txt), end + 95)].strip(),
                "tgt_snippet": tgt["text"][:180],
            }
            if is_abroge:
                subdiv_abroge.append(row)
            else:
                subdiv_missing.append(row)

        # 1. Blocs romains (II..X)
        for m in _SUB_REF_ROM_SELF_RE.finditer(txt_noacc):
            if not _ctx_ok(m.start()):
                continue
            rom = m.group("rom")
            st = struct_by_key[src_key]
            if rom in st["romans_abroge"]:
                _rec(True, src_key, rom, m.start(), m.end())
            elif rom not in st["romans"]:
                _rec(False, src_key, rom, m.start(), m.end())

        for m in _SUB_REF_ROM_ART_RE.finditer(txt_noacc):
            if not _ctx_ok(m.start()):
                continue
            tk = _resolve(m.group("num"), m.end())
            if not tk:
                continue
            rom = m.group("rom")
            st = struct_by_key[tk]
            if rom in st["romans_abroge"]:
                _rec(True, tk, rom, m.start(), m.end())
            elif rom not in st["romans"]:
                _rec(False, tk, rom, m.start(), m.end())

        # 2. Items numérotés (1°..30°)
        if "°" in txt or "º" in txt:
            for m in _SUB_REF_ITEM_SELF_RE.finditer(txt_noacc):
                if not _ctx_ok(m.start()):
                    continue
                it = int(m.group("item"))
                st = struct_by_key[src_key]
                if it in st["items_abroge"]:
                    _rec(True, src_key, f"{it}°", m.start(), m.end())
                elif it not in st["items"]:
                    _rec(False, src_key, f"{it}°", m.start(), m.end())

            for m in _SUB_REF_ITEM_ART_RE.finditer(txt_noacc):
                if not _ctx_ok(m.start()):
                    continue
                tk = _resolve(m.group("num"), m.end())
                if not tk:
                    continue
                it = int(m.group("item"))
                st = struct_by_key[tk]
                if it in st["items_abroge"]:
                    _rec(True, tk, f"{it}°", m.start(), m.end())
                elif it not in st["items"]:
                    _rec(False, tk, f"{it}°", m.start(), m.end())

    return subdiv_abroge, subdiv_missing


def is_regulatory_num(norm_num: str) -> bool:
    return bool(re.match(r"^(?:R|D|A)\d", norm_num))


def is_legislative_num(norm_num: str) -> bool:
    return bool(re.match(r"^(?:LO|L)\d", norm_num))


def _extract_candidate_nums_raw(arts_seg: str) -> list[tuple[str, str]]:
    seg = _NOISE_TAIL_RE.sub("", arts_seg)
    seg = _NOISE_SUBITEM_RE.sub(" ", seg)
    out: list[tuple[str, str]] = []
    for cm in _CANDIDATE_ART_RE.finditer(seg):
        raw_num = cm.group(1).strip()
        norm_num = normalize_art_num(raw_num)
        if not norm_num:
            continue
        if len(norm_num) == 4 and norm_num.isdigit() and 1950 <= int(norm_num) <= 2035:
            continue
        out.append((raw_num, norm_num))
    return out


def extract_constit_censures(constit_tar: Path) -> list[dict]:
    """
    Scanne `Freemium_constit_global_*.tar.gz` pour extraire les articles de codes
    explicitement déclarés « contraires à la Constitution » dans le dispositif (`DÉCIDE :`).
    """
    if not constit_tar.exists():
        return []
    pattern_tuple, alias_to_slug = build_code_alias_matcher(set(CODES.keys()))
    forward_pat, _, _ = pattern_tuple

    censures: list[dict] = []
    with tarfile.open(constit_tar, "r|gz") as tar:
        for m in tar:
            if not m.isfile() or not m.name.endswith(".xml"):
                continue
            f = tar.extractfile(m)
            if f is None:
                continue
            try:
                root = ET.fromstring(f.read())
            except ET.ParseError:
                continue
            nat = (root.findtext(".//NATURE") or "").strip().upper()
            if nat not in ("QPC", "DC"):
                continue
            date_dec = (root.findtext(".//DATE_DEC") or "").strip()
            if date_dec < "2010-01-01":
                continue
            bloc = root.find(".//BLOC_TEXTUEL")
            if bloc is None:
                continue
            raw_text = " ".join("".join(bloc.itertext()).split())
            dm = _DECIDE_SECTION_RE.search(raw_text)
            if not dm:
                continue
            dispositif = dm.group(1)[:3000]
            if not _QPC_CENSURE_RE.search(dispositif):
                continue

            dec_num = (root.findtext(".//NUMERO") or "").strip()
            dec_id = (root.findtext(".//ID") or "").strip()
            # Découper en phrases du dispositif et ne retenir que les phrases de censure directe
            for sent in re.split(r"(?<=[.;])\s+", dispositif):
                if not _QPC_CENSURE_RE.search(sent):
                    continue
                norm_sent = strip_accents_lower(sent)
                # Exclure les censures portant uniquement sur une rédaction antérieure déjà remplacée
                if "dans sa redaction resultant" in norm_sent or "dans leur redaction resultant" in norm_sent:
                    # On garde quand même la date de décision : on ne signalera dans LEGI QUE si la version VIGUEUR est antérieure à date_dec !
                    pass
                for fm in forward_pat.finditer(norm_sent):
                    slug = alias_to_slug.get(fm.group("f_code"))
                    if not slug:
                        continue
                    for raw_c, norm_c in _extract_candidate_nums_raw(fm.group("f_arts")):
                        censures.append({
                            "dec_id": dec_id,
                            "dec_num": f"{dec_num} {nat}",
                            "date_dec": date_dec,
                            "code_slug": slug,
                            "art_num_raw": raw_c,
                            "art_norm": norm_c,
                            "sentence": sent.strip()[:260],
                        })
    return censures


def analyze_articles_in_memory(
    *,
    alive_nums: dict[str, set[str]],
    dead_nums: dict[str, dict[str, tuple[str, str]]],
    vigueur_articles: list[dict],
    constit_censures: list[dict] | None = None,
) -> dict:
    """
    Exécute l'ensemble des vérifications statiques 5 familles (0 €) en mémoire.
    """
    all_slugs = set(alive_nums.keys()) | set(dead_nums.keys())
    pattern_tuple, alias_to_slug = build_code_alias_matcher(all_slugs)
    forward_pat, reverse_pat, code_tail_pat = pattern_tuple

    prefixed_codes = {
        sl
        for sl, nums in alive_nums.items()
        if nums and sum(1 for x in nums if re.match(r"^(?:LO|L|R|D|A)\d", x)) / len(nums) > 0.70
    }

    # Index rapide (code_slug, norm_num) -> article VIGUEUR (pour croisement QPC)
    vigueur_by_key: dict[tuple[str, str], dict] = {}
    for a in vigueur_articles:
        vigueur_by_key[(a["code_slug"], a["norm_num"])] = a

    dangling_abroge: list[dict] = []
    orphan_decrees: list[dict] = []
    self_refs: list[dict] = []
    defunct_insts: list[dict] = []
    francs_hits: list[dict] = []
    held_unconstit: list[dict] = []
    numbering_faults: list[dict] = []
    wording_dup_words: list[dict] = []
    wording_unbalanced: list[dict] = []
    wording_threshold_gaps: list[dict] = []

    seen_dangling: set[tuple[str, str, str]] = set()
    seen_self: set[str] = set()
    seen_defunct: set[tuple[str, str]] = set()

    for art in vigueur_articles:
        src_slug = art["code_slug"]
        src_id = art["art_id"]
        src_num_raw = art["num"]
        src_num = art["norm_num"]
        text_orig = art["text"]
        paragraphs = art.get("paragraphs") or []
        if not text_orig:
            continue
        norm_text = strip_accents_lower(text_orig)
        src_is_reg = is_regulatory_num(src_num)

        # --- FAMILLE `outdated` : Francs français ---
        if "franc" in norm_text and not _FRANCS_EXCLUDE_RE.search(norm_text):
            fm = _FRANCS_RE.search(norm_text)
            if fm:
                francs_hits.append({
                    "code_slug": src_slug,
                    "art_id": src_id,
                    "art_num": src_num_raw,
                    "match": fm.group("amt").strip(),
                    "snippet": text_orig[max(0, fm.start() - 60) : min(len(text_orig), fm.end() + 80)].strip(),
                })

        # --- FAMILLE `outdated` : Institutions/tribunaux officiellement supprimés ---
        for inst_key, inst_lbl, inst_pat in DEFUNCT_INSTITUTIONS:
            im = inst_pat.search(norm_text)
            if not im:
                continue
            ctx = norm_text[max(0, im.start() - 90) : min(len(norm_text), im.end() + 90)]
            if _HISTORICAL_CTX_RE.search(ctx):
                continue
            # Exclure Nouvelle-Calédonie / Polynésie / Wallis pour TI/TGI (où des TPI existent)
            if inst_key in ("TI", "TGI") and any(
                om in norm_text for om in ("nouvelle-caledonie", "polynesie", "wallis", "saint-pierre", "mayotte")
            ):
                continue
            dk = (src_id, inst_key)
            if dk not in seen_defunct:
                seen_defunct.add(dk)
                defunct_insts.append({
                    "code_slug": src_slug,
                    "art_id": src_id,
                    "art_num": src_num_raw,
                    "institution_key": inst_key,
                    "institution_label": inst_lbl,
                    "date_debut": art.get("date_debut", ""),
                    "snippet": text_orig[max(0, im.start() - 60) : min(len(text_orig), im.end() + 100)].strip(),
                })

        # --- FAMILLE `numbering` : Doublons & sauts de subdivisions romaines (I.-, II.-, III.-) ---
        if paragraphs and not _ABROGE_MENTION_RE.search(text_orig):
            rom_heads: list[str] = []
            for p in paragraphs:
                rm = _ROMAN_HEAD_RE.match(p)
                if rm:
                    rom_heads.append(rm.group(1))
            if len(rom_heads) >= 2:
                # Doublon (ex: deux "II.-" au niveau racine)
                counts_r = Counter(rom_heads)
                dups = [k for k, v in counts_r.items() if v >= 2]
                if dups:
                    numbering_faults.append({
                        "kind": "DUPLICATE_SUBDIVISION",
                        "code_slug": src_slug,
                        "art_id": src_id,
                        "art_num": src_num_raw,
                        "detail": f"Subdivision(s) de premier niveau dupliquée(s) : {', '.join(dups)} (séquence : {' → '.join(rom_heads)})",
                        "snippet": text_orig[:220],
                    })
                else:
                    # Saut (ex: I.- puis III.- sans II.- ni mention d'abrogation)
                    idxs = [_ROMAN_IDX[r] for r in rom_heads if r in _ROMAN_IDX]
                    if idxs and idxs == sorted(idxs):
                        missing = [
                            _ROMAN_ORDER[k]
                            for k in range(idxs[0], idxs[-1])
                            if k not in idxs
                        ]
                        if missing:
                            numbering_faults.append({
                                "kind": "SKIPPED_SUBDIVISION",
                                "code_slug": src_slug,
                                "art_id": src_id,
                                "art_num": src_num_raw,
                                "detail": f"Subdivision(s) sautée(s) sans mention d'abrogation : {', '.join(missing)} (séquence : {' → '.join(rom_heads)})",
                                "snippet": text_orig[:220],
                            })

        # --- FAMILLE `wording` : Mots doublés involontaires ("le le", "de de", "et et"...) ---
        dw = _DUP_WORD_RE.search(text_orig)
        if dw:
            # Éviter les faux positifs dans les formules mathématiques/tableaux ou noms composés
            frag = text_orig[max(0, dw.start() - 50) : min(len(text_orig), dw.end() + 70)].strip()
            # Exclure "de de" suivi d'une majuscule (nom de particule nobiliaire/géographique) ou "en en" (gérondif rare)
            word_low = dw.group(1).lower()
            after_tok = text_orig[dw.end() : dw.end() + 15].lstrip()
            if not (word_low == "de" and after_tok and after_tok[0].isupper()) and word_low != "en":
                wording_dup_words.append({
                    "code_slug": src_slug,
                    "art_id": src_id,
                    "art_num": src_num_raw,
                    "match": dw.group(0),
                    "snippet": frag,
                })

        # --- FAMILLE `wording` : Guillemets français non fermés (`«` vs `»`) ---
        n_open_g = text_orig.count("«")
        n_close_g = text_orig.count("»")
        if n_open_g != n_close_g and abs(n_open_g - n_close_g) == 1 and len(text_orig) <= 4000:
            # Exclure les citations multi-paragraphes où LEGI répète « au début de chaque alinéa (n_open > n_close + 1 déjà exclu)
            wording_unbalanced.append({
                "code_slug": src_slug,
                "art_id": src_id,
                "art_num": src_num_raw,
                "detail": f"Guillemets français déséquilibrés : {n_open_g} « vs {n_close_g} »",
                "snippet": text_orig[:220],
            })

        # --- FAMILLE `wording` / `logic` : Trou de seuil strict (< X et > X sans = X) ---
        if ("inférieur" in text_orig.lower() or "inferieur" in norm_text) and ("supérieur" in text_orig.lower() or "superieur" in norm_text):
            if not _INCLUSIVE_GUARD_RE.search(text_orig):
                lts = {(re.sub(r"\s+", "", m.group(1)), m.group(2).lower()[:3]) for m in _STRICT_LT_RE.finditer(text_orig)}
                gts = {(re.sub(r"\s+", "", m.group(1)), m.group(2).lower()[:3]) for m in _STRICT_GT_RE.finditer(text_orig)}
                gaps = lts & gts
                if gaps:
                    val_s, unit_s = sorted(gaps)[0]
                    wording_threshold_gaps.append({
                        "code_slug": src_slug,
                        "art_id": src_id,
                        "art_num": src_num_raw,
                        "threshold": f"{val_s} ({unit_s})",
                        "detail": f"Trou de seuil potentiel sur `{val_s}` : « inférieur à {val_s} » et « supérieur à {val_s} » sans mention d'égalité (`égal`, `au moins`, `au plus`).",
                        "snippet": text_orig[:260],
                    })

        # --- FAMILLE `reference` : Renvois vers articles ABROGÉS / Décrets zombies / Auto-renvois ---
        if "article" not in norm_text:
            continue

        def _check_ref(tgt_slug: str, raw_cand: str, norm_cand: str, ctx_start: int, ctx_end: int, explicit: bool) -> None:
            ctx_window = norm_text[max(0, ctx_start - 90) : min(len(norm_text), ctx_end + 90)]
            if _HISTORICAL_CTX_RE.search(ctx_window):
                return

            # Auto-renvoi absurde : l'article se cite explicitement par son propre numéro (hors titres d'annexes)
            if tgt_slug == src_slug and norm_cand == src_num:
                if explicit and src_id not in seen_self and "annexe" not in src_num_raw.lower():
                    seen_self.add(src_id)
                    self_refs.append({
                        "code_slug": src_slug,
                        "art_id": src_id,
                        "art_num": src_num_raw,
                        "snippet": text_orig[max(0, ctx_start - 50) : min(len(text_orig), ctx_end + 90)].strip(),
                    })
                return

            tgt_alive = alive_nums.get(tgt_slug, set())
            if norm_cand in tgt_alive:
                return
            if " " in raw_cand:
                toks = raw_cand.split()
                for k in range(len(toks) - 1, 0, -1):
                    if normalize_art_num(" ".join(toks[:k])) in tgt_alive:
                        return
            if tgt_slug in prefixed_codes and not re.match(r"^(?:LO|L|R|D|A)\d", norm_cand):
                return

            dedup_key = (src_id, tgt_slug, norm_cand)
            if dedup_key in seen_dangling:
                return
            seen_dangling.add(dedup_key)

            dead_info = dead_nums.get(tgt_slug, {}).get(norm_cand)
            if dead_info is not None:
                etat_mort, date_fin = dead_info
                rec = {
                    "src_code": src_slug,
                    "src_art_id": src_id,
                    "src_art_num": src_num_raw,
                    "tgt_code": tgt_slug,
                    "tgt_art_num": raw_cand,
                    "tgt_norm": norm_cand,
                    "tgt_etat": etat_mort,
                    "tgt_date_fin": date_fin,
                    "same_code": src_slug == tgt_slug,
                    "explicit": explicit,
                    "snippet": text_orig[max(0, ctx_start - 40) : min(len(text_orig), ctx_end + 80)].strip(),
                }
                dangling_abroge.append(rec)
                if src_is_reg and is_legislative_num(norm_cand) and src_slug == tgt_slug:
                    orphan_decrees.append(rec)

        for m in _SAME_CODE_RE.finditer(norm_text):
            for raw_c, norm_c in _extract_candidate_nums_raw(m.group("arts")):
                _check_ref(src_slug, raw_c, norm_c, m.start(), m.end(), explicit=True)

        for m in forward_pat.finditer(norm_text):
            tgt = alias_to_slug.get(m.group("f_code"))
            if not tgt:
                continue
            for raw_c, norm_c in _extract_candidate_nums_raw(m.group("f_arts")):
                _check_ref(tgt, raw_c, norm_c, m.start(), m.end(), explicit=True)

        if "notamment" in norm_text:
            for m in reverse_pat.finditer(norm_text):
                pref = norm_text[max(0, m.start() - 120) : m.start()]
                cm = code_tail_pat.search(pref)
                if not cm:
                    continue
                tgt = alias_to_slug.get(cm.group("r_code"))
                if not tgt:
                    continue
                for raw_c, norm_c in _extract_candidate_nums_raw(m.group("r_arts")):
                    _check_ref(tgt, raw_c, norm_c, m.start(), m.end(), explicit=True)

        if not forward_pat.search(norm_text):
            for m in _IMPLICIT_PREFIXED_RE.finditer(norm_text):
                tail = norm_text[m.end() : m.end() + 70]
                if _OTHER_TEXT_AFTER_RE.match(tail):
                    continue
                raw_c = m.group("num").strip()
                norm_c = normalize_art_num(raw_c)
                if norm_c:
                    _check_ref(src_slug, raw_c, norm_c, m.start(), m.end(), explicit=False)

    # --- FAMILLE `outdated` (QPC) : Articles censurés par le Conseil constitutionnel encore VIGUEUR ---
    seen_qpc: set[tuple[str, str]] = set()
    for cen in constit_censures or []:
        key = (cen["code_slug"], cen["art_norm"])
        art_v = vigueur_by_key.get(key)
        if not art_v:
            continue
        # Critère rigoureux : la version VIGUEUR actuelle est ANTÉRIEURE à la décision de censure QPC/DC
        # (et décision antérieure à 2025-11-01 pour exclure les abrogations différées encore en cours de délai)
        art_dd = art_v.get("date_debut", "")
        if art_dd and cen["date_dec"] < "2025-11-01" and art_dd < cen["date_dec"]:
            qkey = (art_v["art_id"], cen["dec_num"])
            if qkey not in seen_qpc:
                seen_qpc.add(qkey)
                held_unconstit.append({
                    "code_slug": cen["code_slug"],
                    "art_id": art_v["art_id"],
                    "art_num": art_v["num"],
                    "art_date_debut": art_dd,
                    "dec_id": cen["dec_id"],
                    "dec_num": cen["dec_num"],
                    "date_dec": cen["date_dec"],
                    "sentence": cen["sentence"],
                })

    # --- FAMILLE `reference` (subdivisions) : renvois cassés vers II/III/IV ou 1°..30° abrogés/inexistants ---
    subdiv_abroge, subdiv_missing = detect_broken_subdivision_refs(
        vigueur_articles=vigueur_articles,
        alias_to_slug=alias_to_slug,
        prefixed_codes=prefixed_codes,
    )

    return {
        "summary": {
            "codes_scanned": len(alive_nums),
            "vigueur_articles_scanned": len(vigueur_articles),
            "dangling_ref_abroge": len(dangling_abroge),
            "dangling_ref_abroge_explicit": sum(1 for x in dangling_abroge if x["explicit"]),
            "orphan_decrees": len(orphan_decrees),
            "dangling_subdiv_abroge": len(subdiv_abroge),
            "dangling_subdiv_missing": len(subdiv_missing),
            "self_references": len(self_refs),
            "defunct_institutions": len(defunct_insts),
            "anachronism_francs": len(francs_hits),
            "held_unconstitutional_qpc": len(held_unconstit),
            "numbering_faults": len(numbering_faults),
            "wording_dup_words": len(wording_dup_words),
            "wording_unbalanced_guillemets": len(wording_unbalanced),
            "wording_threshold_gaps": len(wording_threshold_gaps),
        },
        "top_codes_dangling_abroge": Counter(x["src_code"] for x in dangling_abroge).most_common(15),
        "top_defunct_institutions": Counter(x["institution_key"] for x in defunct_insts).most_common(20),
        "dangling_ref_abroge": dangling_abroge,
        "orphan_decrees": orphan_decrees,
        "dangling_subdiv_abroge": subdiv_abroge,
        "dangling_subdiv_missing": subdiv_missing,
        "self_references": self_refs,
        "defunct_institutions": defunct_insts,
        "anachronism_francs": francs_hits,
        "held_unconstitutional_qpc": held_unconstit,
        "numbering_faults": numbering_faults,
        "wording_dup_words": wording_dup_words,
        "wording_unbalanced_guillemets": wording_unbalanced,
        "wording_threshold_gaps": wording_threshold_gaps,
    }


def scan_legi_tar(tar_path: Path, constit_tar: Path | None = None) -> dict:
    """Passe streaming unique sur `Freemium_legi_global_*.tar.gz` + croisement `CONSTIT`."""
    lid_to_slug = {meta["legitext_id"]: slug for slug, meta in CODES.items()}
    alive_nums: dict[str, set[str]] = defaultdict(set)
    dead_nums: dict[str, dict[str, tuple[str, str]]] = defaultdict(dict)
    vigueur_articles: list[dict] = []

    censures = extract_constit_censures(constit_tar) if constit_tar and constit_tar.exists() else []
    if censures:
        print(f"[LEGI-LINT] {len(censures):,} citations de censure QPC/DC extraites depuis {constit_tar.name}", flush=True)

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
            num_raw = (root.findtext(".//META_ARTICLE/NUM") or "").strip()
            norm_num = normalize_art_num(num_raw)
            if not norm_num:
                continue

            scanned += 1
            if scanned % 100_000 == 0:
                print(f"  [LEGI-LINT] {scanned:,} versions lues ({len(vigueur_articles):,} VIGUEUR)...", flush=True)

            if etat in ALIVE_STATES:
                alive_nums[slug].add(norm_num)
                if etat == "VIGUEUR":
                    art_id = (root.findtext(".//META_COMMUN/ID") or "").strip()
                    date_debut = (root.findtext(".//META_ARTICLE/DATE_DEBUT") or "").strip()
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
                        "text": text,
                        "paragraphs": paragraphs,
                    })
            elif etat in DEAD_STATES:
                date_fin = (root.findtext(".//META_ARTICLE/DATE_FIN") or "").strip()
                prev = dead_nums[slug].get(norm_num)
                if prev is None or date_fin > prev[1]:
                    dead_nums[slug][norm_num] = (etat, date_fin)

    print(
        f"[LEGI-LINT] Scan terminé : {scanned:,} versions lues, {len(vigueur_articles):,} articles VIGUEUR dans {len(alive_nums)} codes.",
        flush=True,
    )
    return analyze_articles_in_memory(
        alive_nums=dict(alive_nums),
        dead_nums={k: dict(v) for k, v in dead_nums.items()},
        vigueur_articles=vigueur_articles,
        constit_censures=censures,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compilateur / Linter statique 5 familles du droit français (0 €).")
    parser.add_argument(
        "--tar",
        type=Path,
        default=PROJECT_ROOT / "extracted" / "Freemium_legi_global_20261108-140000.tar.gz",
    )
    parser.add_argument(
        "--constit-tar",
        type=Path,
        default=PROJECT_ROOT / "extracted" / "opendata" / "Freemium_constit_global_20261108-140000.tar.gz",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "db" / "legi_linter_report.json",
    )
    parser.add_argument(
        "--update-subdivs-from-cache",
        type=Path,
        default=None,
        help="Met à jour uniquement les renvois cassés vers subdivisions depuis db/legi_vigueur_cache.json (~60 s).",
    )
    args = parser.parse_args(argv)

    if args.update_subdivs_from_cache is not None:
        vigueur_articles = json.loads(args.update_subdivs_from_cache.read_text(encoding="utf-8"))
        all_slugs = {a["code_slug"] for a in vigueur_articles}
        _, alias_to_slug = build_code_alias_matcher(all_slugs)
        nums_by_code: dict[str, set[str]] = defaultdict(set)
        for a in vigueur_articles:
            nums_by_code[a["code_slug"]].add(a["norm_num"])
        prefixed_codes = {
            sl for sl, nums in nums_by_code.items()
            if nums and sum(1 for x in nums if re.match(r"^(?:LO|L|R|D|A)\d", x)) / len(nums) > 0.70
        }
        sub_ab, sub_miss = detect_broken_subdivision_refs(vigueur_articles, alias_to_slug, prefixed_codes)
        res = json.loads(args.output.read_text(encoding="utf-8"))
        res["dangling_subdiv_abroge"] = sub_ab
        res["dangling_subdiv_missing"] = sub_miss
        res["summary"]["dangling_subdiv_abroge"] = len(sub_ab)
        res["summary"]["dangling_subdiv_missing"] = len(sub_miss)
        args.output.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[LEGI-LINT] Subdivisions mises à jour -> {args.output} | SUBDIV_ABROGEE={len(sub_ab)} | SUBDIV_INEXISTANTE={len(sub_miss)}")
        return 0

    res = scan_legi_tar(args.tar, constit_tar=args.constit_tar)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    s = res["summary"]
    print("\n================ COMPILATEUR LEGI — 5 FAMILLES (0 €) ================")
    print(f"  Codes analysés / Articles VIGUEUR               : {s['codes_scanned']} / {s['vigueur_articles_scanned']:,}")
    print(f"  [reference] Pointeurs morts (ABROGÉ/TRANSFÉRÉ)  : {s['dangling_ref_abroge']:,}")
    print(f"  [reference] Décrets zombies (R/D/A -> L abrogé) : {s['orphan_decrees']:,}")
    print(f"  [reference] Auto-renvois explicites             : {s['self_references']:,}")
    print(f"  [outdated]  Institutions/tribunaux disparus     : {s['defunct_institutions']:,}")
    print(f"  [outdated]  Montants encore en francs           : {s['anachronism_francs']:,}")
    print(f"  [outdated]  Articles censurés QPC/DC VIGUEUR    : {s['held_unconstitutional_qpc']:,}")
    print(f"  [numbering] Doublons / sauts de subdivisions    : {s['numbering_faults']:,}")
    print(f"  [wording]   Mots doublés (« le le », « de de ») : {s['wording_dup_words']:,}")
    print(f"  [wording]   Guillemets déséquilibrés (« / »)    : {s['wording_unbalanced_guillemets']:,}")
    print(f"  [wording]   Trous de seuils (< X et > X)        : {s['wording_threshold_gaps']:,}")
    print(f"\nTop institutions disparues : {res['top_defunct_institutions'][:10]}")
    print(f"Rapport complet sauvegardé -> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
