"""
Extracteur & cartographe LEGI v2 :
- Supporte LEGI_EXTRACTED_ROOT via .env (évite de dupliquer les 7 Go XML)
- Détecte automatiquement la nature juridique (L. / LO. / R. / D. / A. / mixte)
- Corrige le bug de troncature de la v1 (gère aussi les sections <= 15 articles très longs)
- Corrige le bug de cartographie v1 qui ignorait les articles directs des sections non-feuilles
"""
from __future__ import annotations
from collections import Counter
import csv
from dataclasses import dataclass, field
import html
import os
from pathlib import Path
import re

from .config import INVENTORY_DIR, PROJECT_ROOT
from . import codes as _codes

TITRE_TA_RE = re.compile(r"<TITRE_TA>(.*?)</TITRE_TA>", re.DOTALL)
ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
LINK_SECTION_RE = re.compile(r"<LIEN_SECTION_TA([^>]*)>(.*?)</LIEN_SECTION_TA>", re.DOTALL)
LINK_ART_RE = re.compile(r"<LIEN_ART([^>]*)/>")
ETAT_RE = re.compile(r"<ETAT>(.*?)</ETAT>")
NUM_RE = re.compile(r"<NUM>(.*?)</NUM>", re.DOTALL)
DATE_DEBUT_RE = re.compile(r"<DATE_DEBUT>(.*?)</DATE_DEBUT>")
DATE_FIN_RE = re.compile(r"<DATE_FIN>(.*?)</DATE_FIN>")
BLOC_CONTENU_RE = re.compile(r"<BLOC_TEXTUEL>.*?<CONTENU>(.*?)</CONTENU>", re.DOTALL)
CONTENU_RE = re.compile(r"<CONTENU>(.*?)</CONTENU>", re.DOTALL)
TAG_RE = re.compile(r"<[^>]+>")


def get_extracted_root() -> Path:
    env_path = os.environ.get("LEGI_EXTRACTED_ROOT")
    if env_path:
        return Path(env_path)
    return (
        PROJECT_ROOT
        / "extracted"
        / "legi"
        / "global"
        / "code_et_TNC_en_vigueur"
        / "code_en_vigueur"
        / "LEGI"
    )


def _id_to_relpath(id_: str, kind: str) -> tuple[Path, str, str]:
    if kind == "ARTI":
        prefix, sub, type_dir = "LEGIARTI", "article", "ARTI"
    elif kind == "SCTA":
        prefix, sub, type_dir = "LEGISCTA", "section_ta", "SCTA"
    else:
        raise ValueError(f"Type inconnu: {kind}")
    digits = id_.replace(prefix, "")
    parts = [digits[i : i + 2] for i in range(0, 10, 2)]
    return Path(*parts, f"{id_}.xml"), sub, type_dir


def _legitext_folder(code_legitext_id: str, extracted_root: Path | None = None) -> Path:
    root = extracted_root or get_extracted_root()
    digits = code_legitext_id.replace("LEGITEXT", "")
    parts = [digits[i : i + 2] for i in range(0, 10, 2)]
    return root / "TEXT" / parts[0] / parts[1] / parts[2] / parts[3] / parts[4] / code_legitext_id


def _section_path(section_id: str, code_legitext_id: str, extracted_root: Path | None = None) -> Path:
    rel, sub, type_dir = _id_to_relpath(section_id, "SCTA")
    return _legitext_folder(code_legitext_id, extracted_root) / sub / "LEGI" / type_dir / rel


def _article_path(article_id: str, code_legitext_id: str, extracted_root: Path | None = None) -> Path:
    rel, sub, type_dir = _id_to_relpath(article_id, "ARTI")
    return _legitext_folder(code_legitext_id, extracted_root) / sub / "LEGI" / type_dir / rel


def detect_article_nature(num: str, path_hint: str = "") -> str:
    """Identifie la nature juridique d'un article à partir de son numéro (L., LO., R., D., A.)."""
    s = (num or "").strip().upper()
    if s.startswith("LO") or s.startswith("L.O"):
        return "LO"
    if s.startswith("L"):
        return "L"
    if s.startswith("R"):
        return "R"
    if s.startswith("D"):
        return "D"
    if s.startswith("A"):
        return "A"
    # Codes sans préfixe (ex: Code civil, Code pénal ancien) -> vérifier le chemin
    p = (path_hint or "").lower()
    if "réglementaire" in p or "reglementaire" in p:
        return "R"
    return "L"


def detect_dominant_nature(articles: list[Article], path_hint: str = "") -> str:
    if not articles:
        return "INCONNUE"
    counts = Counter(detect_article_nature(a.num, path_hint) for a in articles)
    total = len(articles)
    top_nat, top_n = counts.most_common(1)[0]
    labels = {
        "L": "Législative (L. — Loi ordinaire)",
        "LO": "Législative organique (LO.)",
        "R": "Réglementaire (R. — Décret en Conseil d'État)",
        "D": "Réglementaire (D. — Décret simple)",
        "A": "Réglementaire (A. — Arrêté)",
    }
    if top_n / total >= 0.8:
        return labels.get(top_nat, top_nat)
    summary = ", ".join(f"{k}:{v}" for k, v in counts.most_common())
    return f"Mixte ({summary})"


_L_REF_RE = re.compile(r"\bL\.?\s*(\d{1,4}(?:-\d+)+[\w-]*)", re.IGNORECASE)
_TITLE_REG_ART_RE = re.compile(r"\b([RDA]\.?\s*\d{1,4}(?:-\d+)+[\w-]*)", re.IGNORECASE)
_CHAP_PREFIX_RE = re.compile(r"^(\d{2}-\d{2}|\d{1,4})")
_L_INDEX_CACHE: dict[str, tuple[set[str], set[str]]] = {}


def index_active_l_articles(
    code_legitext_id: str,
    *,
    extracted_root: Path | None = None,
) -> tuple[set[str], set[str]]:
    """
    Indexe tous les articles législatifs (L./LO.) en vigueur d'un code LEGI.
    Retourne (stems_exacts ex: {'123-1'}, chapitres ex: {'123'}).
    """
    cache_key = f"{extracted_root or get_extracted_root()}::{code_legitext_id}"
    if cache_key in _L_INDEX_CACHE:
        return _L_INDEX_CACHE[cache_key]

    art_dir = _legitext_folder(code_legitext_id, extracted_root) / "article"
    stems: set[str] = set()
    chapters: set[str] = set()
    if art_dir.exists():
        for p in art_dir.rglob("LEGIARTI*.xml"):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            em = ETAT_RE.search(txt)
            if not em or em.group(1).strip().upper() != "VIGUEUR":
                continue
            nm = NUM_RE.search(txt)
            if not nm:
                continue
            clean = re.sub(r"\s+", "", nm.group(1).strip().upper())
            if clean.startswith("LO"):
                stem = re.sub(r"^L\.?O\.?", "", clean)
            elif clean.startswith("L"):
                stem = re.sub(r"^L\.?", "", clean)
            else:
                continue
            if stem:
                stems.add(stem)
                m = _CHAP_PREFIX_RE.match(stem)
                if m:
                    chapters.add(m.group(1))
                m_num = re.match(r"(\d+)", stem)
                if m_num:
                    chapters.add(m_num.group(1))
    _L_INDEX_CACHE[cache_key] = (stems, chapters)
    return stems, chapters


def detect_statutory_dependency(
    *,
    code_legitext_id: str,
    title: str,
    path: str,
    payload_text: str,
    article_nums: list[str] | None = None,
    nature_dominante: str = "",
    extracted_root: Path | None = None,
) -> dict:
    """
    Détermine si une section réglementaire (R./D./A.) est un règlement d'application
    adossé à une base législative L. active (art. 21 Const.) ou potentiellement autonome (art. 37).
    """
    is_reg = (
        "Réglementaire" in nature_dominante
        or "réglementaire" in path.lower()
        or "reglementaire" in path.lower()
        or "arrêté" in path.lower()
        or "annexe" in title.lower()
    )
    if not is_reg:
        return {
            "is_regulatory": False,
            "is_implementing_decree": False,
            "linked_l_articles": [],
            "linked_l_chapters": [],
            "summary": "Disposition législative (L.)",
        }

    stems, chapters = index_active_l_articles(code_legitext_id, extracted_root=extracted_root)
    explicit_l: list[str] = []
    seen_l: set[str] = set()
    for m in _L_REF_RE.finditer(f"{title} {path} {payload_text or ''}"):
        ref = f"L. {m.group(1)}"
        if ref not in seen_l:
            seen_l.add(ref)
            explicit_l.append(ref)

    nums = list(article_nums or [])
    if not nums:
        nums = re.findall(r"^Article\s+([A-Z]\.?\s*\d[\w-]*)", payload_text or "", re.MULTILINE)
    # Cas des annexes et titres/en-têtes d'articles citant des articles R./D./A. ("Annexe I à l'article D353-59", etc.)
    art_headers = " ".join(re.findall(r"^Article\s+[^\n]+", payload_text or "", re.MULTILINE))
    for am in _TITLE_REG_ART_RE.finditer(f"{title} {path} {art_headers}"):
        nums.append(am.group(1))

    mirror_l: list[str] = []
    chap_l: set[str] = set()
    for an in nums:
        clean = re.sub(r"\s+", "", an.upper())
        stem = re.sub(r"^[RDA]\.?", "", clean)
        if stem in stems:
            ref = f"L. {stem}"
            if ref not in seen_l:
                seen_l.add(ref)
                mirror_l.append(ref)
        mc = _CHAP_PREFIX_RE.match(stem)
        if mc:
            ch = mc.group(1)
            if ch in chapters:
                chap_l.add(f"L. {ch}-*")
            # Adaptations Outre-mer (ex. R. 961-1 -> Livre IX L. 9xx ou Livre I L. 1xx)
            if len(ch) == 3 and ch.startswith("9"):
                if ch in chapters or ("9" + ch[1:]) in chapters:
                    chap_l.add(f"L. {ch}-*")
                chap_l.add("Livre IX (adaptation législative outre-mer, art. L. 9xx)")
        m_num = re.match(r"(\d+)", stem)
        if m_num and m_num.group(1) in chapters:
            chap_l.add(f"L. {m_num.group(1)}-*")

    linked_articles = (explicit_l + mirror_l)[:12]
    linked_chapters = sorted(chap_l)[:6]
    is_impl = bool(linked_articles or linked_chapters)

    if is_impl:
        refs_str = ", ".join(linked_articles[:6] or linked_chapters[:4])
        summary = (
            f"Règlement d'application (art. 21 Const.) lié à des articles L. actifs ({refs_str}). "
            "Abrogation sèche impossible par décret seul : utiliser LOI_PUIS_DECRET si suppression de fond, "
            "ou DECRET_APPLICATION_ALLEGEMENT si simple allègement de procédure à loi constante."
        )
    else:
        summary = (
            "Aucune base législative L. directe détectée dans le code — vérifier s'il s'agit d'un "
            "règlement autonome (art. 37 Const.) ou d'un texte transitoire caduc (DECRET_AUTONOME)."
        )

    return {
        "is_regulatory": True,
        "is_implementing_decree": is_impl,
        "linked_l_articles": linked_articles,
        "linked_l_chapters": linked_chapters,
        "summary": summary,
    }


@dataclass
class Article:
    id: str
    num: str
    etat: str
    date_debut: str
    date_fin: str
    contenu: str

    def to_text(self, max_article_chars: int = 12_000) -> str:
        body = self.contenu
        if len(body) > max_article_chars:
            half = max_article_chars // 2 - 40
            body = (
                body[:half]
                + f"\n[... article tronqué : {len(self.contenu):,} car. au total ...]\n"
                + body[-half:]
            )
        return f"Article {self.num} (en vigueur depuis {self.date_debut or '?'})\n{body}"


@dataclass
class Section:
    id: str
    title: str
    path: str
    code_id: str
    code_titre: str
    depth: int
    articles: list[Article] = field(default_factory=list)
    sub_section_ids: list[str] = field(default_factory=list)
    nb_abroges_skipped: int = 0


def _clean_text(html_text: str) -> str:
    txt = TAG_RE.sub(" ", html_text)
    txt = html.unescape(txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def parse_article_xml(xml_text: str, art_id: str) -> Article:
    num = NUM_RE.search(xml_text)
    etat = ETAT_RE.search(xml_text)
    dd = DATE_DEBUT_RE.search(xml_text)
    df = DATE_FIN_RE.search(xml_text)
    # Priorité stricte à <BLOC_TEXTUEL><CONTENU> (évite de capturer <NOTA><CONTENU> qui précède parfois le texte !)
    cont = BLOC_CONTENU_RE.search(xml_text) or CONTENU_RE.search(xml_text)
    return Article(
        id=art_id,
        num=(num.group(1).strip() if num else ""),
        etat=(etat.group(1).strip() if etat else ""),
        date_debut=(dd.group(1).strip() if dd else ""),
        date_fin=(df.group(1).strip() if df else ""),
        contenu=_clean_text(cont.group(1) if cont else ""),
    )


def load_section(
    section_id: str,
    code_legitext_id: str,
    *,
    extracted_root: Path | None = None,
) -> Section | None:
    p = _section_path(section_id, code_legitext_id, extracted_root)
    if not p.exists():
        return None
    xml = p.read_text(encoding="utf-8", errors="ignore")
    title_m = TITRE_TA_RE.search(xml)
    title = _clean_text(title_m.group(1)) if title_m else ""

    sub_section_ids: list[str] = []
    for m in LINK_SECTION_RE.finditer(xml):
        attrs = dict(ATTR_RE.findall(m.group(1)))
        sid = attrs.get("id", "")
        if sid and attrs.get("etat", "").upper() == "VIGUEUR":
            sub_section_ids.append(sid)

    article_ids: list[str] = []
    abroges = 0
    for m in LINK_ART_RE.finditer(xml):
        attrs = dict(ATTR_RE.findall(m.group(1)))
        etat = attrs.get("etat", "").upper()
        if etat != "VIGUEUR":
            abroges += 1
            continue
        aid = attrs.get("id", "")
        if aid:
            article_ids.append(aid)

    articles: list[Article] = []
    for art_id in article_ids:
        ap = _article_path(art_id, code_legitext_id, extracted_root)
        if not ap.exists():
            continue
        art = parse_article_xml(ap.read_text(encoding="utf-8", errors="ignore"), art_id)
        if art.contenu:
            articles.append(art)

    return Section(
        id=section_id,
        title=title,
        path="",
        code_id=code_legitext_id,
        code_titre="",
        depth=0,
        articles=articles,
        sub_section_ids=sub_section_ids,
        nb_abroges_skipped=abroges,
    )


def build_section_payload(
    section: Section,
    *,
    max_chars: int = 85_000,
    max_article_chars: int = 12_000,
) -> tuple[str, bool]:
    """
    Construit le texte des articles en exploitant les grandes fenêtres Claude/Gemini
    tout en garantissant une borne stricte même si un seul article est géant.
    """
    rendered = [a.to_text(max_article_chars=max_article_chars) for a in section.articles]
    total_chars = sum(len(b) for b in rendered)
    if total_chars <= max_chars:
        return "\n\n".join(rendered), False

    # Échantillonnage stratifié (début / milieu / fin) jusqu'à respecter max_chars
    n = len(rendered)
    if n <= 6:
        # Peu d'articles mais très longs : répartir équitablement le budget
        per_art = max(1_500, (max_chars - 300) // max(1, n))
        clipped = [
            b[:per_art] + ("\n[... tronqué ...]" if len(b) > per_art else "")
            for b in rendered
        ]
        header = (
            f"[NOTE: section très longue ({total_chars:,} car. sur {n} articles). "
            f"Chaque article a été plafonné à {per_art:,} car.]\n\n"
        )
        return header + "\n\n".join(clipped), True

    # Sélection stratifiée priorisant début, milieu, fin
    indices: list[int] = []
    # Ordre de priorité : extrémités puis milieu puis remplissage régulier
    step_candidates = (
        [0, 1, 2, n - 1, n - 2, n // 2, n // 2 - 1, n // 2 + 1]
        + list(range(3, n - 2, max(1, (n - 5) // 12)))
    )
    seen: set[int] = set()
    budget = max_chars - 400
    used = 0
    for idx in step_candidates:
        if 0 <= idx < n and idx not in seen:
            block_len = len(rendered[idx]) + 2
            if used + block_len <= budget or not indices:
                seen.add(idx)
                indices.append(idx)
                used += block_len
    indices.sort()
    header = (
        f"[NOTE: section longue ({n} articles, {total_chars:,} car.). "
        f"Échantillon stratifié de {len(indices)} articles représentatifs (début, milieu, fin).]\n\n"
    )
    return header + "\n\n".join(rendered[i] for i in indices), True


def estimate_tokens(text: str) -> int:
    """Estimation prudente pour le français juridique (~3.3 caractères / token)."""
    return max(1, int(len(text) / 3.3))


# ---------------------------------------------------------------------------
# Leviers d'optimisation locale (0 €) avant appel API :
#   1. Filtrage des sections d'adaptation / compteurs Outre-mer
#   2. Fusion des micro-sections sœurs d'un même chapitre (même nature L./R.)
# ---------------------------------------------------------------------------

_OVERSEAS_PATH_RE = re.compile(
    r"(?:outre-mer|nouvelle-cal[eé]donie|polyn[eé]sie\s+fran[cç]aise|wallis[- ]et[- ]futuna|"
    r"terres\s+australes|saint-pierre[- ]et[- ]miquelon|saint-barth[eé]lemy|saint-martin|"
    r"mayotte|guadeloupe|guyane|martinique|la\s+r[eé]union|collectivit[eé]s?\s+d'outre-mer|"
    r"d[eé]partements?\s+d'outre-mer)",
    re.IGNORECASE,
)

_OVERSEAS_COUNTER_RE = re.compile(
    r"(?:nouvelle-cal[eé]donie|polyn[eé]sie\s+fran[cç]aise|wallis[- ]et[- ]futuna|terres\s+australes|"
    r"sont\s+applicables[^.;]{0,80}?dans\s+leur\s+r[eé]daction\s+r[eé]sultant)",
    re.IGNORECASE,
)


def is_overseas_section(
    title: str,
    path: str,
    payload: str = "",
    *,
    counters_only: bool = False,
) -> bool:
    """
    Identifie les sections d'adaptation territoriale Outre-mer (notamment les tableaux « compteurs »
    d'applicabilité COM) qui dupliquent le droit métropolitain sans réforme autonome.
    """
    hdr = f"{path} {title}"
    if counters_only:
        return bool(_OVERSEAS_COUNTER_RE.search(hdr) or _OVERSEAS_COUNTER_RE.search(payload[:1500]))
    return bool(_OVERSEAS_PATH_RE.search(hdr) or _OVERSEAS_COUNTER_RE.search(payload[:1500]))


def parent_breadcrumb(path: str) -> str:
    """Retourne le chemin parent (chapitre / sous-section) d'une section feuille."""
    parts = [p.strip() for p in (path or "").split(">") if p.strip()]
    return " > ".join(parts[:-1]) if len(parts) > 1 else (parts[0] if parts else "")


def merge_small_sibling_sections(
    entries: list[dict],
    *,
    max_single_chars: int = 2_400,
    max_merged_chars: int = 8_000,
) -> list[dict]:
    """
    Regroupe les micro-sections sœurs consécutives (<= max_single_chars) partageant :
      - le même code (`code_slug`),
      - le même parent (`parent_breadcrumb(path)`),
      - la même nature juridique dominante (`nature_dominante` : jamais de mélange L. et R. !).

    Réduit de 25 à 35 % le nombre d'appels API (économie de tokens cache_read + sortie)
    tout en donnant un contexte de chapitre plus riche au modèle.
    """
    if not entries:
        return []

    merged_out: list[dict] = []
    bucket: list[dict] = []
    bucket_chars = 0
    bucket_key: tuple[str, str, str] | None = None

    def _flush() -> None:
        nonlocal bucket, bucket_chars, bucket_key
        if not bucket:
            return
        if len(bucket) == 1:
            merged_out.append(bucket[0])
        else:
            first = bucket[0]
            titles = [e["title"] for e in bucket]
            sids = [e["section_id"] for e in bucket]
            merged_payload = "\n\n".join(
                f"=== [{e['title']}] ===\n{e['payload']}" for e in bucket
            )
            all_articles = [a for e in bucket for a in e.get("articles", [])]
            all_base_l: list[str] = []
            for e in bucket:
                for ref in e.get("base_l_list", []):
                    if ref not in all_base_l:
                        all_base_l.append(ref)
            all_alerts: list[str] = []
            for e in bucket:
                for al in e.get("linter_alerts", []):
                    if al not in all_alerts:
                        all_alerts.append(al)
            merged_out.append({
                "section_id": first["section_id"],
                "merged_section_ids": sids,
                "code_slug": first["code_slug"],
                "code_id": first["code_id"],
                "code_titre": first["code_titre"],
                "title": f"{titles[0]} (+ {len(bucket) - 1} sous-sections sœurs)",
                "path": parent_breadcrumb(first["path"]) or first["path"],
                "depth": max(0, int(first.get("depth", 1)) - 1),
                "nb_articles": sum(int(e["nb_articles"]) for e in bucket),
                "nature_dominante": first["nature_dominante"],
                "payload": merged_payload,
                "truncated": any(e.get("truncated") for e in bucket),
                "articles": all_articles,
                "base_l_list": all_base_l[:12],
                "base_legislative_summary": first.get("base_legislative_summary", ""),
                # None = centralité inconnue : la somme reste inconnue si une section l'est
                "citations_externes_total": (
                    None
                    if any(e.get("citations_externes_total", 0) is None for e in bucket)
                    else sum(int(e.get("citations_externes_total", 0)) for e in bucket)
                ),
                "citations_externes_max": (
                    None
                    if any(e.get("citations_externes_max", 0) is None for e in bucket)
                    else max(int(e.get("citations_externes_max", 0)) for e in bucket)
                ),
                "juri_decisions_total": sum(int(e.get("juri_decisions_total", 0)) for e in bucket),
                "juri_admin_count": sum(int(e.get("juri_admin_count", 0)) for e in bucket),
                "juri_judiciaire_count": sum(int(e.get("juri_judiciaire_count", 0)) for e in bucket),
                "juri_constit_count": sum(int(e.get("juri_constit_count", 0)) for e in bucket),
                "linter_alerts": all_alerts[:5],
                "ambiguity_score_max": max(int(e.get("ambiguity_score_max", 0)) for e in bucket),
            })
        bucket = []
        bucket_chars = 0
        bucket_key = None

    for e in entries:
        plen = len(e.get("payload") or "")
        key = (e["code_slug"], parent_breadcrumb(e["path"]), e["nature_dominante"])
        if plen > max_single_chars or not key[1]:
            _flush()
            merged_out.append(e)
            continue
        if bucket and (key != bucket_key or bucket_chars + plen + 40 > max_merged_chars):
            _flush()
        bucket.append(e)
        bucket_chars += plen + 40
        bucket_key = key

    _flush()
    return merged_out


def cartograph_code(slug: str, *, extracted_root: Path | None = None) -> Path:
    """
    Cartographie améliorée v2 d'un code LEGI :
    contrairement à la v1, capture AUSSI les articles en vigueur rattachés directement
    à une section non-feuille (articles introductifs de Titre/Chapitre).
    """
    cfg = _codes.CODES[slug]
    legitext_id = cfg["legitext_id"]
    folder = _legitext_folder(legitext_id, extracted_root)
    struct_file = folder / "texte" / "struct" / f"{legitext_id}.xml"
    if not struct_file.exists():
        raise FileNotFoundError(
            f"Snapshot LEGI introuvable pour {slug}: {struct_file}\n"
            "Téléchargez l'archive LEGI DILA et renseignez LEGI_EXTRACTED_ROOT dans .env."
        )

    text = struct_file.read_text(encoding="utf-8", errors="ignore")
    roots = []
    for m in LINK_SECTION_RE.finditer(text):
        attrs = dict(ATTR_RE.findall(m.group(1)))
        if attrs.get("etat", "").upper() == "VIGUEUR":
            roots.append(attrs.get("id", ""))

    visited: set[str] = set()
    rows: list[dict] = []

    def walk(sid: str, depth: int, parent_path: list[str]):
        if not sid or sid in visited:
            return
        visited.add(sid)
        p = _section_path(sid, legitext_id, extracted_root)
        if not p.exists():
            return
        xml = p.read_text(encoding="utf-8", errors="ignore")
        tm = TITRE_TA_RE.search(xml)
        title = _clean_text(tm.group(1)) if tm else ""
        cur_path = parent_path + [title] if title else parent_path

        subs = []
        for m in LINK_SECTION_RE.finditer(xml):
            attrs = dict(ATTR_RE.findall(m.group(1)))
            if attrs.get("etat", "").upper() == "VIGUEUR":
                subs.append(attrs.get("id", ""))

        vigueur_arts = 0
        for m in LINK_ART_RE.finditer(xml):
            attrs = dict(ATTR_RE.findall(m.group(1)))
            if attrs.get("etat", "").upper() == "VIGUEUR":
                vigueur_arts += 1

        # v2 fix : on enregistre toute section ayant des articles directs en vigueur
        # (qu'elle soit feuille pure OU qu'elle contienne des articles introductifs avant sous-sections)
        if vigueur_arts > 0:
            rows.append({
                "id": sid,
                "depth": depth,
                "nb_articles": vigueur_arts,
                "path": " > ".join(cur_path),
                "title": title,
            })

        for sub_id in subs:
            walk(sub_id, depth + 1, cur_path)

    for root_id in roots:
        walk(root_id, 1, [])

    INVENTORY_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = cfg["leaves_csv"]
    with out_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "depth", "nb_articles", "path", "title"])
        w.writeheader()
        w.writerows(rows)
    return out_csv
