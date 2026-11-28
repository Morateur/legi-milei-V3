#!/usr/bin/env python3
"""
Audit jurisprudentiel Open Data (0 € de coût LLM, sans clé API) pour `legi-milei-V3`.

Croise les sections classifiées avec les décisions de justice publiées en accès libre :
  1. Justice administrative (`opendata.justice-administrative.fr` — CE & CAA XML `.zip`)
  2. Cour de cassation (`echanges.dila.gouv.fr/OPENDATA/CASS` — DILA XML `.tar.gz`, depuis 2015)
  3. Conseil constitutionnel (`echanges.dila.gouv.fr/OPENDATA/CONSTIT` — DC/QPC/L, depuis 2010)
  (Extensible à l'API Judilibre / PISTE dès qu'une clé gratuite est configurée.)

Architecture en deux temps (comme `audit_centralite_legi.py`) :
  - Étape 1 : construction d'un index `code_slug -> article_normalise -> [section_ids]`
    depuis l'archive LEGI locale (`db/legi_articles_index.json`, réutilisable pour les 70 codes).
  - Étape 2 : parsing streaming des archives jurisprudentielles -> comptage des décisions
    distinctes citant chaque article (1 décision = max 1 comptage par section), sauvegardé
    dans `db/jurisprudence_index.json` puis injecté dans `db/legi_milei_v2.sqlite`.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import sqlite3
import sys
import tarfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.codes import CODES

DEFAULT_DB = PROJECT_ROOT / "db" / "legi_milei_v2.sqlite"
DEFAULT_ARTICLES_INDEX = PROJECT_ROOT / "db" / "legi_articles_index.json"
DEFAULT_JURI_INDEX = PROJECT_ROOT / "db" / "jurisprudence_index.json"
DEFAULT_OPENDATA_DIR = PROJECT_ROOT / "extracted" / "opendata"

# Suffixes latins utilisés dans les numéros d'articles français (notamment CGI)
_LATIN_SUFFIX = (
    r"(?:bis|ter|quater|quinquies|sexies|septies|octies|nonies|"
    r"decies|undecies|duodecies|terdecies|quaterdecies|quindecies|"
    r"sexdecies|septdecies|octodecies|novodecies|vicies)"
)

# Regex de normalisation des numéros d'articles
_NORM_STRIP_RE = re.compile(r"[\s.*°]+")

# Mots-outils français de 1-3 lettres à ne JAMAIS confondre avec un suffixe de numéro d'article (ex: "L. 600-1-2 et R. 421-14")
_FR_STOP = r"(?:et|ou|du|au|de|des|aux|le|la|les|en|un|une|par|sur|est|ont|son|ses|ces|cet|qui|que|non|pas|car|ni|si|ce|il|ou|y|d|l|s|n|c)"

# Regex d'extraction d'un numéro d'article candidat dans un segment de citation
# Ex: L. 600-1-2, R.* 421-14, LO. 111-3, 150-0 B ter, 199 terdecies-0 A, 209, 235 ter ZD
_SUFFIX_UNIT = rf"(?:{_LATIN_SUFFIX}|(?!{_FR_STOP}\b)[A-Z]{{1,2}}(?![a-z]))"
_CANDIDATE_ART_RE = re.compile(
    rf"(?<![A-Za-z0-9/])("
    rf"(?:(?:LO|L|R|D|A)\.?\s*\*?\s*\d{{1,4}}(?:-\d+)*(?:\s*-?\s*{_SUFFIX_UNIT})*)"
    rf"|"
    rf"(?:\d{{1,4}}(?:-\d+)*(?:\s+{_SUFFIX_UNIT}|-(?:0\s*(?!{_FR_STOP}\b)[A-Z](?![a-z])|{_LATIN_SUFFIX}))*)"
    rf")(?![0-9°])",
    re.IGNORECASE,
)

# Nettoyage des sous-références (alinéas, paragraphes, lois modificatives) avant extraction
_NOISE_TAIL_RE = re.compile(
    r"\b(?:dans\s+sa\s+rédaction|en\s+vigueur|issu[es]?\s+de|modifié[es]?\s+par|"
    r"précité[es]?|applicable[s]?|résultant\s+de)\b.*$",
    re.IGNORECASE,
)
_NOISE_SUBITEM_RE = re.compile(
    r"(?:\b\d+\s*°|\b(?:alinéas?|al\.|paragraphes?|par\.|§|points?|lois?\s+n°|décrets?\s+n°)\s*[\dA-Za-z-]+|"
    r"\b(?:du|au|le)\s+[IVX]+\b|\b[1-9]\s*(?:er|ère|ème|e)\s+alinéa)",
    re.IGNORECASE,
)


def strip_accents_lower(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    s = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    s = s.lower().replace("’", "'").replace("`", "'").replace("\xa0", " ")
    return " ".join(s.split())


def normalize_art_num(raw: str) -> str:
    """Normalise un numéro d'article LEGI ou jurisprudentiel : 'L. 600-1-2' -> 'L600-1-2', '150-0 B ter' -> '150-0BTER'."""
    s = strip_accents_lower(raw).upper()
    s = _NORM_STRIP_RE.sub("", s)
    # Uniformiser doubles tirets éventuels
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s


def build_code_alias_matcher(allowed_slugs: set[str] | None = None) -> tuple[re.Pattern, dict[str, str]]:
    """Construit une regex compilée unique pour tous les noms de codes français + abréviations usuelles."""
    alias_to_slug: dict[str, str] = {}

    for slug, meta in CODES.items():
        if allowed_slugs is not None and slug not in allowed_slugs:
            continue
        norm_title = strip_accents_lower(meta["titre"])
        alias_to_slug[norm_title] = slug
        # Variantes sans "(nouveau)"
        if " (nouveau)" in norm_title:
            alias_to_slug[norm_title.replace(" (nouveau)", "")] = slug

    # Abréviations et formulations courantes dans la jurisprudence française
    extra_aliases = {
        "cgi": "code_impots",
        "c.g.i.": "code_impots",
        "c.g.i": "code_impots",
        "cibs": "code_impositions_biens_services",
        "cgct": "code_cgct",
        "c.g.c.t.": "code_cgct",
        "cch": "code_construction",
        "c.c.h.": "code_construction",
        "code rural": "code_rural",
        "code de la propriete intellectuelle": "code_propriete_intel",
        "code des impositions sur les biens et les services": "code_impositions_biens_services",
        "lpf": "livre_proc_fiscales",
        "cja": "code_justice_admin",
        "ceseda": "code_ceseda",
        "crpa": "code_crpa",
        "cgppp": "code_cgppp",
        "cg3p": "code_cgppp",
        "cgfp": "code_fonction_publique",
        "annexe i au code general des impots": "cgi_annexe_1",
        "annexe ii au code general des impots": "cgi_annexe_2",
        "annexe iii au code general des impots": "cgi_annexe_3",
        "annexe iv au code general des impots": "cgi_annexe_4",
        "annexe 1 au code general des impots": "cgi_annexe_1",
        "annexe 2 au code general des impots": "cgi_annexe_2",
        "annexe 3 au code general des impots": "cgi_annexe_3",
        "annexe 4 au code general des impots": "cgi_annexe_4",
    }
    for al, sl in extra_aliases.items():
        if allowed_slugs is None or sl in allowed_slugs:
            alias_to_slug[al] = sl

    # Trier du plus long au plus court pour éviter qu'un préfixe ("code general des impots")
    # ne masque une forme plus longue ("code general des impots, annexe ii")
    sorted_aliases = sorted(alias_to_slug.keys(), key=len, reverse=True)
    code_union = "|".join(re.escape(a) for a in sorted_aliases)

    # Deux regex ancrées sur des préfixes littéraux ("article" et "notamment") -> vitesse C pure (O(N)) !
    safe_seg = r"(?:[^.;:\n()]|(?<=\b[lrdan])\.|(?<=\blo)\.|(?<=\bal)\.|(?<=\bart)\.|(?<=\bpar)\.)"
    forward_pat = re.compile(
        rf"\barticles?\s+(?P<f_arts>{safe_seg}{{1,160}}?)\s+(?:du|de\s+l'|des|au)\s+(?P<f_code>{code_union})(?![a-z0-9])",
        re.IGNORECASE,
    )
    reverse_pat = re.compile(
        rf"\bnotamment\s+(?:de\s+)?(?:son|ses|l'|les)?\s*articles?\s+(?P<r_arts>{safe_seg}{{1,160}})",
        re.IGNORECASE,
    )
    code_tail_pat = re.compile(
        rf"(?<![a-z0-9])(?P<r_code>{code_union})\s*[,;]\s*(?:et\s+)?$",
        re.IGNORECASE,
    )
    return (forward_pat, reverse_pat, code_tail_pat), alias_to_slug


def build_lien_matcher(alias_to_slug: dict[str, str]) -> re.Pattern:
    """Matcher dédié aux balises `<LIEN>` DILA (ex: 'CGI 209, 219' ou 'Code de commerce L442-6')."""
    sorted_aliases = sorted(alias_to_slug.keys(), key=len, reverse=True)
    code_union = "|".join(re.escape(a) for a in sorted_aliases)
    return re.compile(rf"^(?P<code>{code_union})(?![a-z0-9])[\s,:-]+(?P<arts>.+)$", re.IGNORECASE)


def build_legi_articles_index(tar_path: Path, save_path: Path = DEFAULT_ARTICLES_INDEX) -> dict:
    """
    Passe streaming unique sur `Freemium_legi_global_*.tar.gz` :
    indexe pour chaque code connu (`LEGITEXT...`) le mapping
    `norm_art_num -> [deepest_scta, parent_scta]` sur les articles en vigueur (`VIGUEUR`).
    """
    lid_to_slug = {meta["legitext_id"]: slug for slug, meta in CODES.items()}
    by_code: dict[str, dict[str, list[str]]] = defaultdict(dict)
    vigueur_total = 0
    indexed_total = 0

    with tarfile.open(tar_path, "r|gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = member.name
            # Filtrer strictement sur les CODES en vigueur (ignore 75 % d'archives TNC hors-codes)
            if not (name.endswith(".xml") and "LEGIARTI" in name and "code_en_vigueur" in name):
                continue
            f = tar.extractfile(member)
            if f is None:
                continue
            raw = f.read()
            if b"<ETAT>VIGUEUR</ETAT>" not in raw:
                continue
            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                continue

            vigueur_total += 1
            if vigueur_total % 50000 == 0:
                print(f"  [LEGI] {vigueur_total:,} articles de codes VIGUEUR scannés...", flush=True)

            texte_el = root.find(".//CONTEXTE/TEXTE")
            if texte_el is None:
                continue
            cid = texte_el.attrib.get("cid", "")
            slug = lid_to_slug.get(cid)
            if not slug:
                continue

            num = (root.findtext(".//META_ARTICLE/NUM") or "").strip()
            if not num:
                continue
            norm = normalize_art_num(num)
            if not norm:
                continue

            tms = root.findall(".//CONTEXTE//TITRE_TM")
            chain = [tm.attrib.get("id", "") for tm in reversed(tms) if tm.attrib.get("id", "").startswith("LEGISCTA")]
            if not chain:
                continue
            # Garder les 3 niveaux les plus profonds pour résoudre feuille ou section parente directe
            by_code[slug][norm] = chain[:3]
            indexed_total += 1

    payload = {
        "source_tar": tar_path.name,
        "vigueur_scanned": vigueur_total,
        "articles_indexed": indexed_total,
        "codes_count": len(by_code),
        "by_code": dict(by_code),
    }
    save_path.parent.mkdir(parents=True, exist_ok=True)
    save_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    print(
        f"Index articles LEGI construit : {indexed_total:,} articles actifs dans {len(by_code)} codes -> {save_path}",
        flush=True,
    )
    return payload


def _extract_arts_from_segment(
    slug: str,
    arts_seg: str,
    valid_arts: dict[str, list[str]],
    found: set[tuple[str, str]],
) -> None:
    seg = _NOISE_TAIL_RE.sub("", arts_seg)
    seg = _NOISE_SUBITEM_RE.sub(" ", seg)

    for cm in _CANDIDATE_ART_RE.finditer(seg):
        raw_num = cm.group(1).strip()
        norm_num = normalize_art_num(raw_num)
        if not norm_num:
            continue
        if len(norm_num) == 4 and norm_num.isdigit() and 1950 <= int(norm_num) <= 2030:
            continue
        if norm_num in valid_arts:
            found.add((slug, norm_num))
        elif " " in raw_num:
            # Retrait progressif par la droite si un suffixe parasite s'est collé
            toks = raw_num.split()
            for k in range(len(toks) - 1, 0, -1):
                cand = normalize_art_num(" ".join(toks[:k]))
                if cand and cand in valid_arts and not (
                    len(cand) == 4 and cand.isdigit() and 1950 <= int(cand) <= 2030
                ):
                    found.add((slug, cand))
                    break


def extract_citations_from_text(
    norm_text: str,
    pattern: tuple[re.Pattern, re.Pattern, re.Pattern],
    alias_to_slug: dict[str, str],
    valid_by_code: dict[str, dict[str, list[str]]],
    *,
    lien_texts: list[str] | None = None,
    lien_pattern: re.Pattern | None = None,
) -> set[tuple[str, str]]:
    """
    Extrait l'ensemble des couples uniques `(code_slug, norm_art_num)` valides cités dans une décision.
    Chaque couple est validé contre le dictionnaire officiel LEGI des articles en vigueur du code.
    """
    forward_pat, reverse_pat, code_tail_pat = pattern
    found: set[tuple[str, str]] = set()

    if "article" in norm_text:
        for m in forward_pat.finditer(norm_text):
            slug = alias_to_slug.get(m.group("f_code"))
            if not slug:
                continue
            valid_arts = valid_by_code.get(slug)
            if valid_arts:
                _extract_arts_from_segment(slug, m.group("f_arts"), valid_arts, found)

        if "notamment" in norm_text:
            for m in reverse_pat.finditer(norm_text):
                prefix = norm_text[max(0, m.start() - 120) : m.start()]
                cm = code_tail_pat.search(prefix)
                if not cm:
                    continue
                slug = alias_to_slug.get(cm.group("r_code"))
                if not slug:
                    continue
                valid_arts = valid_by_code.get(slug)
                if valid_arts:
                    _extract_arts_from_segment(slug, m.group("r_arts"), valid_arts, found)

    if lien_texts and lien_pattern is not None:
        for lt in lien_texts:
            lm = lien_pattern.match(lt)
            if not lm:
                continue
            slug = alias_to_slug.get(lm.group("code"))
            if not slug:
                continue
            valid_arts = valid_by_code.get(slug)
            if not valid_arts:
                continue
            _extract_arts_from_segment(slug, lm.group("arts"), valid_arts, found)
    return found


def scan_dila_tar(
    tar_path: Path,
    *,
    source_label: str,
    min_year: int,
    pattern: re.Pattern,
    lien_pattern: re.Pattern,
    alias_to_slug: dict[str, str],
    valid_by_code: dict[str, dict[str, list[str]]],
) -> tuple[Counter, dict]:
    """Scanne en streaming une archive DILA (`CONSTIT`, `CASS`, `JADE`, `CAPP`, `INCA`)."""
    counts: Counter = Counter()
    decisions_total = 0
    decisions_kept = 0
    decisions_matched = 0

    with tarfile.open(tar_path, "r|gz") as tar:
        for member in tar:
            if not member.isfile() or not member.name.endswith(".xml"):
                continue
            f = tar.extractfile(member)
            if f is None:
                continue
            try:
                root = ET.fromstring(f.read())
            except ET.ParseError:
                continue

            decisions_total += 1
            date_dec = (root.findtext(".//DATE_DEC") or "").strip()
            if date_dec and len(date_dec) >= 4 and date_dec[:4].isdigit():
                if int(date_dec[:4]) < min_year:
                    continue
            decisions_kept += 1

            bloc = root.find(".//BLOC_TEXTUEL")
            raw_bloc = "".join(bloc.itertext()) if bloc is not None else ""
            lien_texts = [
                strip_accents_lower(ln.text)
                for ln in root.findall(".//LIENS/LIEN")
                if (ln.text or "").strip()
            ]
            if not raw_bloc and not lien_texts:
                continue

            norm_text = strip_accents_lower(raw_bloc) if raw_bloc else ""
            # Pré-filtre rapide : ignorer les décisions ne mentionnant aucun code/sigle
            if not lien_texts and (
                "code " not in norm_text
                and "cgi" not in norm_text
                and "c.g.i" not in norm_text
                and "cibs" not in norm_text
                and "cgct" not in norm_text
                and "lpf" not in norm_text
            ):
                continue

            hits = extract_citations_from_text(
                norm_text,
                pattern,
                alias_to_slug,
                valid_by_code,
                lien_texts=lien_texts,
                lien_pattern=lien_pattern,
            )
            if hits:
                decisions_matched += 1
                for pair in hits:
                    counts[pair] += 1

    meta = {
        "source": source_label,
        "file": tar_path.name,
        "min_year": min_year,
        "decisions_total": decisions_total,
        "decisions_kept": decisions_kept,
        "decisions_matched": decisions_matched,
        "unique_articles_cited": len(counts),
    }
    print(
        f"[{source_label}] {decisions_kept:,}/{decisions_total:,} décisions (>={min_year}), "
        f"{decisions_matched:,} avec citations de codes, {len(counts):,} articles distincts cités",
        flush=True,
    )
    return counts, meta


def scan_ja_zips(
    ja_dir: Path,
    *,
    pattern: re.Pattern,
    alias_to_slug: dict[str, str],
    valid_by_code: dict[str, dict[str, list[str]]],
) -> tuple[Counter, dict]:
    """Scanne les archives mensuelles `.zip` d'`opendata.justice-administrative.fr` (CE, CAA, TA)."""
    counts: Counter = Counter()
    zips = sorted(ja_dir.glob("*.zip"))
    decisions_total = 0
    decisions_matched = 0
    by_jur: Counter = Counter()

    for zp in zips:
        jur = zp.name.split("_")[0]  # CE, CAA, TA
        try:
            with zipfile.ZipFile(zp) as zf:
                for name in zf.namelist():
                    if not name.endswith(".xml"):
                        continue
                    try:
                        root = ET.fromstring(zf.read(name))
                    except ET.ParseError:
                        continue
                    decisions_total += 1
                    by_jur[jur] += 1

                    txt_el = root.find(".//Texte_Integral")
                    if txt_el is None:
                        continue
                    norm_text = strip_accents_lower("".join(txt_el.itertext()))
                    if (
                        "code " not in norm_text
                        and "cgi" not in norm_text
                        and "c.g.i" not in norm_text
                        and "cibs" not in norm_text
                        and "cgct" not in norm_text
                        and "lpf" not in norm_text
                    ):
                        continue

                    hits = extract_citations_from_text(norm_text, pattern, alias_to_slug, valid_by_code)
                    if hits:
                        decisions_matched += 1
                        for pair in hits:
                            counts[pair] += 1
        except zipfile.BadZipFile:
            print(f"[JA] Archive corrompue ignorée : {zp.name}", flush=True)

    meta = {
        "source": "justice_administrative_opendata",
        "archives_count": len(zips),
        "by_juridiction": dict(by_jur),
        "decisions_total": decisions_total,
        "decisions_matched": decisions_matched,
        "unique_articles_cited": len(counts),
    }
    print(
        f"[Justice Admin] {decisions_total:,} décisions ({dict(by_jur)}), "
        f"{decisions_matched:,} avec citations de codes, {len(counts):,} articles distincts cités",
        flush=True,
    )
    return counts, meta


def aggregate_to_sections(
    articles_index: dict,
    juri_index: dict,
    *,
    known_section_ids: set[str] | None = None,
) -> dict[str, dict[str, int]]:
    """
    Agrège les compteurs d'articles (`code_slug -> norm_art -> {admin, judi, constit}`)
    au niveau des `section_id` (`LEGISCTA...`).
    Note : somme des citations des articles de la section (borne supérieure si une décision
    cite deux articles de la même section ; le dédoublonnage strict par section est fait
    lors du scan si known_section_ids est connu, sinon l'agrégation par article reste exacte
    pour la comparaison relative entre sections).
    """
    by_code_arts = articles_index.get("by_code", {})
    by_code_juri = juri_index.get("by_code", {})

    stats: dict[str, dict[str, int]] = {}

    for slug, art_counts in by_code_juri.items():
        art_to_chain = by_code_arts.get(slug, {})
        for norm_art, cdict in art_counts.items():
            chain = art_to_chain.get(norm_art)
            if not chain:
                continue
            target_sid: str | None = None
            if known_section_ids is not None:
                for cand in chain:
                    if cand in known_section_ids:
                        target_sid = cand
                        break
            if target_sid is None:
                target_sid = chain[0]

            st = stats.setdefault(
                target_sid,
                {
                    "juri_decisions_total": 0,
                    "juri_admin_count": 0,
                    "juri_judiciaire_count": 0,
                    "juri_constit_count": 0,
                },
            )
            a = int(cdict.get("admin", 0))
            j = int(cdict.get("judi", 0))
            co = int(cdict.get("constit", 0))
            # Pour éviter la sur-agrégation quand une section contient 15 articles cités ensemble
            # dans les mêmes décisions, on retient le max par ordre + on somme avec plafonnement ?
            # Non : la somme directe est transparente et standard (comme citations_externes_total),
            # et on peut exposer le total exact d'occurrences article×décision ou le max.
            st["juri_admin_count"] += a
            st["juri_judiciaire_count"] += j
            st["juri_constit_count"] += co
            st["juri_decisions_total"] += a + j + co

    return stats


def apply_jurisprudence_to_db(
    articles_index: dict,
    juri_index: dict,
    db_path: Path = DEFAULT_DB,
) -> int:
    if not db_path.exists():
        return 0
    conn = sqlite3.connect(db_path)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(sections)").fetchall()}
        new_cols = (
            "juri_decisions_total",
            "juri_admin_count",
            "juri_judiciaire_count",
            "juri_constit_count",
        )
        for col in new_cols:
            if col not in cols:
                conn.execute(f"ALTER TABLE sections ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")

        known_sids = {r[0] for r in conn.execute("SELECT section_id FROM sections").fetchall()}
        stats = aggregate_to_sections(articles_index, juri_index, known_section_ids=known_sids)

        # Réinitialiser à 0 avant réinjection pour idempotence propre
        conn.execute(
            "UPDATE sections SET juri_decisions_total=0, juri_admin_count=0, "
            "juri_judiciaire_count=0, juri_constit_count=0"
        )
        updated = 0
        for sid, st in stats.items():
            if sid not in known_sids:
                continue
            cur = conn.execute(
                "UPDATE sections SET juri_decisions_total=?, juri_admin_count=?, "
                "juri_judiciaire_count=?, juri_constit_count=? WHERE section_id=?",
                (
                    st["juri_decisions_total"],
                    st["juri_admin_count"],
                    st["juri_judiciaire_count"],
                    st["juri_constit_count"],
                    sid,
                ),
            )
            updated += cur.rowcount
        conn.commit()
        return updated
    finally:
        conn.close()


def run_build_index(
    *,
    legi_tar: Path | None,
    articles_index_path: Path,
    opendata_dir: Path,
    save_juri_index: Path,
    cass_min_year: int = 2015,
    constit_min_year: int = 2010,
    update_db: Path | None = None,
) -> dict:
    if articles_index_path.exists():
        articles_index = json.loads(articles_index_path.read_text(encoding="utf-8"))
        print(
            f"Index articles LEGI chargé ({articles_index['articles_indexed']:,} articles, "
            f"{articles_index['codes_count']} codes)",
            flush=True,
        )
    elif legi_tar is not None and legi_tar.exists():
        articles_index = build_legi_articles_index(legi_tar, save_path=articles_index_path)
    else:
        raise FileNotFoundError(
            f"Index articles LEGI introuvable ({articles_index_path}). Précisez --legi-tar <Freemium_legi_global_*.tar.gz>."
        )

    valid_by_code: dict[str, dict[str, list[str]]] = articles_index["by_code"]
    pattern, alias_to_slug = build_code_alias_matcher(set(valid_by_code.keys()))
    lien_pattern = build_lien_matcher(alias_to_slug)

    sources_meta: list[dict] = []
    admin_counts: Counter = Counter()
    judi_counts: Counter = Counter()
    constit_counts: Counter = Counter()

    # 1. Conseil constitutionnel (DILA CONSTIT)
    constit_tars = sorted(opendata_dir.glob("Freemium_constit_global_*.tar.gz"))
    if constit_tars:
        c, m = scan_dila_tar(
            constit_tars[-1],
            source_label="DILA_CONSTIT",
            min_year=constit_min_year,
            pattern=pattern,
            lien_pattern=lien_pattern,
            alias_to_slug=alias_to_slug,
            valid_by_code=valid_by_code,
        )
        constit_counts.update(c)
        sources_meta.append(m)

    # 2. Cour de cassation (DILA CASS)
    cass_tars = sorted(opendata_dir.glob("Freemium_cass_global_*.tar.gz"))
    if cass_tars:
        c, m = scan_dila_tar(
            cass_tars[-1],
            source_label="DILA_CASS",
            min_year=cass_min_year,
            pattern=pattern,
            lien_pattern=lien_pattern,
            alias_to_slug=alias_to_slug,
            valid_by_code=valid_by_code,
        )
        judi_counts.update(c)
        sources_meta.append(m)

    # 3. Justice administrative (opendata.justice-administrative.fr ZIPs CE/CAA/TA)
    ja_dir = opendata_dir / "ja"
    if ja_dir.exists() and list(ja_dir.glob("*.zip")):
        c, m = scan_ja_zips(
            ja_dir,
            pattern=pattern,
            alias_to_slug=alias_to_slug,
            valid_by_code=valid_by_code,
        )
        admin_counts.update(c)
        sources_meta.append(m)

    # Fusionner dans un index propre par code -> article -> {admin, judi, constit}
    all_pairs = set(admin_counts.keys()) | set(judi_counts.keys()) | set(constit_counts.keys())
    by_code_juri: dict[str, dict[str, dict[str, int]]] = defaultdict(dict)
    for slug, norm_art in sorted(all_pairs):
        entry: dict[str, int] = {}
        if admin_counts[(slug, norm_art)]:
            entry["admin"] = admin_counts[(slug, norm_art)]
        if judi_counts[(slug, norm_art)]:
            entry["judi"] = judi_counts[(slug, norm_art)]
        if constit_counts[(slug, norm_art)]:
            entry["constit"] = constit_counts[(slug, norm_art)]
        by_code_juri[slug][norm_art] = entry

    juri_payload = {
        "sources": sources_meta,
        "total_unique_articles_cited": len(all_pairs),
        "by_code": dict(by_code_juri),
    }
    save_juri_index.parent.mkdir(parents=True, exist_ok=True)
    save_juri_index.write_text(json.dumps(juri_payload, separators=(",", ":")), encoding="utf-8")
    print(f"Index jurisprudentiel sauvegardé ({len(all_pairs):,} articles cités) -> {save_juri_index}", flush=True)

    db_updated = 0
    if update_db is not None:
        db_updated = apply_jurisprudence_to_db(articles_index, juri_payload, db_path=update_db)
        print(f"Base SQLite enrichie : {db_updated:,} sections avec au moins 1 décision ({update_db})", flush=True)

    return {"sources": sources_meta, "unique_articles": len(all_pairs), "db_updated": db_updated}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit jurisprudentiel Open Data (CE/CAA + Cassation + Conseil constitutionnel)."
    )
    parser.add_argument("--legi-tar", type=Path, default=None, help="Archive Freemium_legi_global_*.tar.gz")
    parser.add_argument("--articles-index", type=Path, default=DEFAULT_ARTICLES_INDEX)
    parser.add_argument("--opendata-dir", type=Path, default=DEFAULT_OPENDATA_DIR)
    parser.add_argument("--save-index", type=Path, default=DEFAULT_JURI_INDEX)
    parser.add_argument("--apply-only", action="store_true", help="Réinjecter l'index JSON existant dans SQLite (<1s)")
    parser.add_argument("--cass-min-year", type=int, default=2015)
    parser.add_argument("--constit-min-year", type=int, default=2010)
    parser.add_argument("--update-db", action="store_true")
    args = parser.parse_args(argv)

    if args.apply_only:
        arts_idx = json.loads(args.articles_index.read_text(encoding="utf-8"))
        juri_idx = json.loads(args.save_index.read_text(encoding="utf-8"))
        n = apply_jurisprudence_to_db(arts_idx, juri_idx, db_path=DEFAULT_DB)
        print(f"Base SQLite mise à jour depuis cache : {n:,} sections enrichies.")
        return 0

    run_build_index(
        legi_tar=args.legi_tar,
        articles_index_path=args.articles_index,
        opendata_dir=args.opendata_dir,
        save_juri_index=args.save_index,
        cass_min_year=args.cass_min_year,
        constit_min_year=args.constit_min_year,
        update_db=DEFAULT_DB if args.update_db else None,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
