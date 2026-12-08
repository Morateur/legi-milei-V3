#!/usr/bin/env python3
"""
Compilateur / Linter statique du droit français (Étage 1 — 0 €, 100 % déterministe).

Inspiré de l'approche Lexifina (*"Formally detecting logical errors in US law"*),
analyse en une seule passe streaming l'archive officielle LEGI DILA (`Freemium_legi_global_*.tar.gz`)
pour détecter des anomalies objectives, apolitiques et vérifiables sur Légifrance :

  1. DANGLING_REF_ABROGE     : article VIGUEUR citant explicitement un article dont TOUTES les
                               versions sont ABROGÉES / PÉRIMÉES / TRANSFÉRÉES (hors renvois historiques).
  2. DANGLING_REF_INEXISTANT : article VIGUEUR citant explicitement un numéro d'article inexistant
                               dans le code cible (coquille / faute de frappe législative).
  3. ORPHAN_DECREE           : article réglementaire R./D./A. VIGUEUR renvoyant à un article L. ABROGÉ.
  4. CIRCULAR_REF            : boucle pure de renvois (A -> B -> A) entre articles courts VIGUEUR.
  5. ANACHRONISM_FRANCS      : montants encore exprimés en francs français (hors CFP/CFA/suisses/jours francs).
  6. STALE_REPORT_DEADLINE   : obligations ponctuelles (ex. rapports au Parlement) échues avant 2016
                               toujours en vigueur dans un code.
  7. DUPLICATE_DEFINITION    : même terme défini plusieurs fois au sein d'un même code
                               (matière première pour la détection formelle de contradictions Étage 2).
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
    r"entree?\s+en\s+vigueur|anciennement|supprime[es]?\s+par)",
    re.IGNORECASE,
)

# Citations explicites "article(s) <arts> du présent code" (exclut "du même code", qui renvoie souvent au dernier code étranger cité !)
_SAFE_SEG = r"(?:[^.;:\n()]|(?<=\b[lrdan])\.|(?<=\blo)\.|(?<=\bal)\.|(?<=\bart)\.|(?<=\bpar)\.)"
_SAME_CODE_RE = re.compile(
    rf"\barticles?\s+(?P<arts>{_SAFE_SEG}{{1,110}}?)\s+du\s+present\s+code(?![a-z0-9])",
    re.IGNORECASE,
)
# Pour INEXISTANT, exiger que le segment entre "article(s)" et "du <code>" ne contienne pas de proposition verbale
_NON_LIST_WORD_RE = re.compile(
    r"\b(?:est|sont|peut|peuvent|doit|doivent|fait|font|fixe|fixee|determine|prevu|prevue|mentionne|"
    r"applique|appliquent|ce|cette|ces|lorsque|quand|qui|que|dont|pour|par|sur|sous|dans|avec|sans)\b",
    re.IGNORECASE,
)

# Citations implicites d'articles préfixés dans le corps du texte (ex: "l'article L. 123-4")
# Utilisées uniquement pour détecter un article PROUVÉ ABROGÉ dans le même code (jamais INEXISTANT)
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

# Anachronisme : montants encore en francs français (exclut CFP, CFA, suisses, jours francs, outre-mer Pacifique)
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

# Échéances ponctuelles dépassées depuis > 10 ans (rapports au Parlement / décrets attendus avant 2016)
_STALE_REPORT_RE = re.compile(
    r"(?:gouvernement|ministre|autorite|commission|comite|observatoire|agence)[^.]{0,100}"
    r"(?:remet|presente|transmet|depose|adresse|publie|etablit)[^.]{0,120}"
    r"(?:au\s+plus\s+tard\s+le|avant\s+le)\s+(?:\d{1,2}(?:er)?\s+)?"
    r"(?:janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre)\s+"
    r"(?P<year>19[6-9]\d|200\d|201[0-5])\b",
    re.IGNORECASE,
)

# Définitions explicites ("on entend par « terme »")
_DEF_RE = re.compile(
    r"on\s+entend\s+par\s*[«\"]\s*(?P<term>[^»\"\n]{3,65}?)\s*[»\"]\s*(?P<body_snip>[^.;\n]{10,180})",
    re.IGNORECASE,
)

# Verbes caractéristiques d'un article de pur renvoi (pour détection de cycles)
_PURE_REF_HINT_RE = re.compile(
    r"(?:s'appliqu|sont\s+applicables?|est\s+regi|dans\s+les\s+conditions\s+prevues|"
    r"au\s+sens\s+de\s+l'article|mentionne[es]?\s+a\s+l'article|defini[es]?\s+a\s+l'article)",
    re.IGNORECASE,
)


def clean_xml_text(raw_contenu: str) -> str:
    txt = _TAG_RE.sub(" ", raw_contenu)
    txt = html.unescape(txt)
    return " ".join(txt.split())


def is_regulatory_num(norm_num: str) -> bool:
    return bool(re.match(r"^(?:R|D|A)\d", norm_num))


def is_legislative_num(norm_num: str) -> bool:
    return bool(re.match(r"^(?:LO|L)\d", norm_num))


def _extract_candidate_nums_raw(arts_seg: str) -> list[tuple[str, str]]:
    """Extrait tous les numéros candidats `(raw, norm)` dans un segment de citation."""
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
        # Ignorer les tout petits chiffres isolés (ex. "1", "2", "3") sans préfixe sauf si CGI/civil/pénal
        out.append((raw_num, norm_num))
    return out


def _tarjan_scc(graph: dict[tuple[str, str], set[tuple[str, str]]]) -> list[list[tuple[str, str]]]:
    """Algorithme de Tarjan itératif/récursif pour trouver les composantes fortement connexes (cycles)."""
    index = 0
    indices: dict[tuple[str, str], int] = {}
    lowlink: dict[tuple[str, str], int] = {}
    stack: list[tuple[str, str]] = []
    on_stack: set[tuple[str, str]] = set()
    sccs: list[list[tuple[str, str]]] = []

    sys.setrecursionlimit(max(10_000, len(graph) + 2000))

    def strongconnect(v: tuple[str, str]) -> None:
        nonlocal index
        indices[v] = index
        lowlink[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in graph.get(v, ()):
            if w not in graph:
                continue
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            comp: list[tuple[str, str]] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) >= 2:
                sccs.append(comp)

    for node in list(graph.keys()):
        if node not in indices:
            strongconnect(node)
    return sccs


def analyze_articles_in_memory(
    *,
    alive_nums: dict[str, set[str]],
    dead_nums: dict[str, dict[str, tuple[str, str]]],
    vigueur_articles: list[dict],
) -> dict:
    """
    Exécute l'ensemble des vérifications statiques sur les articles extraits en mémoire.
    Séparé du streaming tar.gz pour être 100 % testable unitairement.
    """
    all_slugs = set(alive_nums.keys()) | set(dead_nums.keys())
    pattern_tuple, alias_to_slug = build_code_alias_matcher(all_slugs)
    forward_pat, reverse_pat, code_tail_pat = pattern_tuple

    # Codes où les articles sont numérotés par lettre (L./R./D./A.) -> évite de prendre un chiffre isolé pour un numéro inexistant
    prefixed_codes = {
        sl
        for sl, nums in alive_nums.items()
        if nums and sum(1 for x in nums if re.match(r"^(?:LO|L|R|D|A)\d", x)) / len(nums) > 0.70
    }

    dangling_abroge: list[dict] = []
    dangling_inexistant: list[dict] = []
    orphan_decrees: list[dict] = []
    francs_hits: list[dict] = []
    stale_deadlines: list[dict] = []
    defs_by_code_term: dict[tuple[str, str], list[dict]] = defaultdict(list)

    # Graphe d'articles courts de pur renvoi pour détecter les cycles purs (A <-> B)
    short_ref_graph: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    short_article_meta: dict[tuple[str, str], dict] = {}

    seen_dangling: set[tuple[str, str, str, str]] = set()

    for art in vigueur_articles:
        src_slug = art["code_slug"]
        src_id = art["art_id"]
        src_num_raw = art["num"]
        src_num = art["norm_num"]
        text_orig = art["text"]
        if not text_orig:
            continue
        norm_text = strip_accents_lower(text_orig)
        src_is_reg = is_regulatory_num(src_num)

        # 1. Anachronisme : montants encore en francs français
        if "franc" in norm_text and not _FRANCS_EXCLUDE_RE.search(norm_text):
            fm = _FRANCS_RE.search(norm_text)
            if fm:
                ctx_start = max(0, fm.start() - 60)
                ctx_end = min(len(text_orig), fm.end() + 80)
                francs_hits.append({
                    "code_slug": src_slug,
                    "art_id": src_id,
                    "art_num": src_num_raw,
                    "match": fm.group("amt").strip(),
                    "snippet": text_orig[ctx_start:ctx_end].strip(),
                })

        # 2. Obligations ponctuelles (rapports au Parlement / gouvernement) échues avant 2016
        if ("avant le " in norm_text or "au plus tard le " in norm_text) and any(
            w in norm_text for w in ("gouvernement", "ministre", "commission", "autorite", "comite", "observatoire")
        ):
            sm = _STALE_REPORT_RE.search(norm_text)
            if sm:
                ctx_s = max(0, sm.start() - 20)
                ctx_e = min(len(text_orig), sm.end() + 60)
                stale_deadlines.append({
                    "code_slug": src_slug,
                    "art_id": src_id,
                    "art_num": src_num_raw,
                    "year": int(sm.group("year")),
                    "snippet": text_orig[ctx_s:ctx_e].strip(),
                })

        # 3. Extraction des définitions explicites ("on entend par « ... »")
        if "on entend par" in norm_text:
            for dm in _DEF_RE.finditer(text_orig):
                term_clean = strip_accents_lower(dm.group("term")).strip(" ,.;:")
                if len(term_clean) >= 3:
                    defs_by_code_term[(src_slug, term_clean)].append({
                        "art_id": src_id,
                        "art_num": src_num_raw,
                        "term_raw": dm.group("term").strip(),
                        "snippet": dm.group("body_snip").strip()[:160],
                    })

        # 4. Vérification des renvois d'articles (explicites + implicites intra-code)
        if "article" not in norm_text:
            continue

        is_short_ref = len(text_orig) <= 450 and bool(_PURE_REF_HINT_RE.search(norm_text))
        if is_short_ref:
            short_article_meta[(src_slug, src_num)] = {
                "art_id": src_id,
                "art_num": src_num_raw,
                "snippet": text_orig[:200],
            }

        def _check_ref(
            tgt_slug: str,
            raw_cand: str,
            norm_cand: str,
            ctx_start: int,
            ctx_end: int,
            explicit: bool,
            clean_list_seg: bool = False,
        ) -> None:
            # Ignorer auto-référence triviale (ex. "du présent article") ou renvoi au même article
            if tgt_slug == src_slug and norm_cand == src_num:
                return
            ctx_window = norm_text[max(0, ctx_start - 90) : min(len(norm_text), ctx_end + 90)]
            if _HISTORICAL_CTX_RE.search(ctx_window):
                return

            tgt_alive = alive_nums.get(tgt_slug, set())
            if norm_cand in tgt_alive:
                if is_short_ref:
                    short_ref_graph[(src_slug, src_num)].add((tgt_slug, norm_cand))
                return

            # Si le radical avant un suffixe isolé mal collé est vivant, ne pas lever de fausse alerte
            if " " in raw_cand:
                toks = raw_cand.split()
                for k in range(len(toks) - 1, 0, -1):
                    alt = normalize_art_num(" ".join(toks[:k]))
                    if alt in tgt_alive:
                        if is_short_ref:
                            short_ref_graph[(src_slug, src_num)].add((tgt_slug, alt))
                        return

            # Pour les codes à préfixes (L./R./D./A.), ignorer les nombres nus sans préfixe (souvent alinéas/renvois partiels)
            if tgt_slug in prefixed_codes and not re.match(r"^(?:LO|L|R|D|A)\d", norm_cand):
                return

            dedup_key = (src_id, tgt_slug, norm_cand)
            if dedup_key in seen_dangling:
                return
            seen_dangling.add(dedup_key)

            snippet = text_orig[max(0, ctx_start - 40) : min(len(text_orig), ctx_end + 80)].strip()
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
                    "snippet": snippet,
                }
                dangling_abroge.append(rec)
                if src_is_reg and is_legislative_num(norm_cand) and src_slug == tgt_slug:
                    orphan_decrees.append(rec)
            elif (
                explicit
                and clean_list_seg
                and norm_cand not in alive_nums.get(src_slug, set())
                and re.match(r"^(?:LO|L|R|D|A)\d{1,4}-\d+", norm_cand)
            ):
                # Ne lever INEXISTANT que sur une liste d'articles pure (sans proposition verbale intercalée)
                # et absente aussi du code source pour garantir ~0 faux positif !
                dangling_inexistant.append({
                    "src_code": src_slug,
                    "src_art_id": src_id,
                    "src_art_num": src_num_raw,
                    "tgt_code": tgt_slug,
                    "tgt_art_num": raw_cand,
                    "tgt_norm": norm_cand,
                    "same_code": src_slug == tgt_slug,
                    "snippet": snippet,
                })

        # A) Citations explicites "article(s) X du présent code"
        for m in _SAME_CODE_RE.finditer(norm_text):
            seg_a = m.group("arts")
            clean_seg = not bool(_NON_LIST_WORD_RE.search(seg_a))
            for raw_c, norm_c in _extract_candidate_nums_raw(seg_a):
                _check_ref(src_slug, raw_c, norm_c, m.start(), m.end(), explicit=True, clean_list_seg=clean_seg)

        # B) Citations explicites "article(s) X du <autre code>"
        for m in forward_pat.finditer(norm_text):
            tgt = alias_to_slug.get(m.group("f_code"))
            if not tgt:
                continue
            seg_f = m.group("f_arts")
            clean_seg = not bool(_NON_LIST_WORD_RE.search(seg_f))
            for raw_c, norm_c in _extract_candidate_nums_raw(seg_f):
                _check_ref(tgt, raw_c, norm_c, m.start(), m.end(), explicit=True, clean_list_seg=clean_seg)

        # C) Visas / reverse "du <code_name>, notamment son article X"
        if "notamment" in norm_text:
            for m in reverse_pat.finditer(norm_text):
                pref = norm_text[max(0, m.start() - 120) : m.start()]
                cm = code_tail_pat.search(pref)
                if not cm:
                    continue
                tgt = alias_to_slug.get(cm.group("r_code"))
                if not tgt:
                    continue
                seg_r = m.group("r_arts")
                clean_seg = not bool(_NON_LIST_WORD_RE.search(seg_r))
                for raw_c, norm_c in _extract_candidate_nums_raw(seg_r):
                    _check_ref(tgt, raw_c, norm_c, m.start(), m.end(), explicit=True, clean_list_seg=clean_seg)

        # D) Citations implicites intra-code préfixées (ex. "l'article L. 123-4" sans autre code mentionné dans l'article)
        # On vérifie que la phrase ne cite pas un autre texte juste après, et on ne retient que les cibles PROUVÉES ABROGÉES dans src_slug
        other_codes_mentioned = bool(forward_pat.search(norm_text))
        if not other_codes_mentioned:
            for m in _IMPLICIT_PREFIXED_RE.finditer(norm_text):
                tail = norm_text[m.end() : m.end() + 70]
                if _OTHER_TEXT_AFTER_RE.match(tail):
                    continue
                raw_c = m.group("num").strip()
                norm_c = normalize_art_num(raw_c)
                if norm_c:
                    _check_ref(src_slug, raw_c, norm_c, m.start(), m.end(), explicit=False)

    # 5. Cycles purs de renvois via Tarjan SCC sur les articles courts de pur renvoi
    sccs = _tarjan_scc(short_ref_graph)
    circular_refs: list[dict] = []
    for comp in sccs:
        circular_refs.append({
            "size": len(comp),
            "nodes": [
                {
                    "code_slug": sl,
                    "art_num": short_article_meta.get((sl, num), {}).get("art_num", num),
                    "art_id": short_article_meta.get((sl, num), {}).get("art_id", ""),
                    "snippet": short_article_meta.get((sl, num), {}).get("snippet", ""),
                }
                for sl, num in sorted(comp)
            ],
        })

    # 6. Définitions multiples du même terme au sein d'un même code
    duplicate_defs: list[dict] = []
    for (sl, term), entries in sorted(defs_by_code_term.items()):
        # Garder uniquement si >= 2 articles DISTINCTS définissent ce terme avec des formulations différentes
        uniq_arts = {e["art_id"]: e for e in entries}
        if len(uniq_arts) >= 2:
            snips = {strip_accents_lower(e["snippet"][:80]) for e in uniq_arts.values()}
            if len(snips) >= 2:
                duplicate_defs.append({
                    "code_slug": sl,
                    "term": term,
                    "count": len(uniq_arts),
                    "occurrences": list(uniq_arts.values())[:6],
                })
    duplicate_defs.sort(key=lambda x: -x["count"])

    # Agrégats par code
    by_code_abroge = Counter(x["src_code"] for x in dangling_abroge)
    by_code_inex = Counter(x["src_code"] for x in dangling_inexistant)
    by_code_orphan = Counter(x["src_code"] for x in orphan_decrees)
    by_code_francs = Counter(x["code_slug"] for x in francs_hits)

    return {
        "summary": {
            "codes_scanned": len(alive_nums),
            "vigueur_articles_scanned": len(vigueur_articles),
            "dangling_ref_abroge": len(dangling_abroge),
            "dangling_ref_abroge_explicit": sum(1 for x in dangling_abroge if x["explicit"]),
            "dangling_ref_inexistant": len(dangling_inexistant),
            "orphan_decrees": len(orphan_decrees),
            "circular_ref_cycles": len(circular_refs),
            "anachronism_francs": len(francs_hits),
            "stale_report_deadlines": len(stale_deadlines),
            "duplicate_definitions": len(duplicate_defs),
        },
        "top_codes_dangling_abroge": by_code_abroge.most_common(15),
        "top_codes_dangling_inexistant": by_code_inex.most_common(15),
        "top_codes_orphan_decrees": by_code_orphan.most_common(15),
        "top_codes_francs": by_code_francs.most_common(15),
        "dangling_ref_abroge": dangling_abroge,
        "dangling_ref_inexistant": dangling_inexistant,
        "orphan_decrees": orphan_decrees,
        "circular_refs": circular_refs,
        "anachronism_francs": francs_hits,
        "stale_report_deadlines": stale_deadlines,
        "duplicate_definitions": duplicate_defs,
    }


def scan_legi_tar(tar_path: Path) -> dict:
    """Passe streaming unique sur `Freemium_legi_global_*.tar.gz` (tous les codes en vigueur)."""
    lid_to_slug = {meta["legitext_id"]: slug for slug, meta in CODES.items()}
    alive_nums: dict[str, set[str]] = defaultdict(set)
    dead_nums: dict[str, dict[str, tuple[str, str]]] = defaultdict(dict)
    vigueur_articles: list[dict] = []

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
                print(f"  [LEGI-LINT] {scanned:,} versions d'articles scannées ({len(vigueur_articles):,} VIGUEUR)...", flush=True)

            if etat in ALIVE_STATES:
                alive_nums[slug].add(norm_num)
                if etat == "VIGUEUR":
                    art_id = (root.findtext(".//META_COMMUN/ID") or "").strip()
                    cont_el = root.find(".//BLOC_TEXTUEL/CONTENU")
                    text = " ".join("".join(cont_el.itertext()).split()) if cont_el is not None else ""
                    vigueur_articles.append({
                        "code_slug": slug,
                        "art_id": art_id,
                        "num": num_raw,
                        "norm_num": norm_num,
                        "text": text,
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
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compilateur / Linter statique du droit français (LEGI, 0 €).")
    parser.add_argument(
        "--tar",
        type=Path,
        default=PROJECT_ROOT / "extracted" / "Freemium_legi_global_20261108-140000.tar.gz",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "db" / "legi_linter_report.json",
    )
    args = parser.parse_args(argv)

    res = scan_legi_tar(args.tar)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    s = res["summary"]
    print("\n================ BILAN COMPILATEUR LEGI (0 €) ================")
    print(f"  Codes analysés                                  : {s['codes_scanned']}")
    print(f"  Articles VIGUEUR analysés                       : {s['vigueur_articles_scanned']:,}")
    print(f"  1. Pointeurs morts vers article ABROGÉ          : {s['dangling_ref_abroge']:,} (dont explicites : {s['dangling_ref_abroge_explicit']:,})")
    print(f"  2. Renvois explicites vers numéro INEXISTANT    : {s['dangling_ref_inexistant']:,}")
    print(f"  3. Décrets/arrêtés zombies (R/D/A -> L abrogé)  : {s['orphan_decrees']:,}")
    print(f"  4. Cycles purs de renvois (A <-> B)             : {s['circular_ref_cycles']:,}")
    print(f"  5. Anachronismes : montants encore en francs    : {s['anachronism_francs']:,}")
    print(f"  6. Rapports/échéances dépassés (< 2016) VIGUEUR : {s['stale_report_deadlines']:,}")
    print(f"  7. Termes définis plusieurs fois (même code)    : {s['duplicate_definitions']:,}")
    print(f"\nRapport complet sauvegardé -> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
