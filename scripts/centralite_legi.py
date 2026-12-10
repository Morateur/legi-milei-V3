#!/usr/bin/env python3
"""
Centralité juridique LEGI — v3.

Mesure, pour chaque article en vigueur, le nombre d'articles en vigueur qui le citent
(degré entrant), à partir des liens `sens="source"` des articles citants.

Sens des liens LEGI, dans le fichier XML d'un article X :
  <LIEN sens="source" id="Y" .../>   ->  X cite Y
  <LIEN sens="cible"  id="Y" .../>   ->  Y cite X

Règles (v2) :
  - article citant : état VIGUEUR ou ABROGE_DIFF, et texte parent actif (/texte/version/) ;
  - types de liens : CITATION et APPLICATION (paramétrable) ;
  - un renvoi vers une ancienne version d'un article encore en vigueur est crédité à la
    version en vigueur, via la lignée <VERSIONS> ;
  - un même article citant ne compte qu'une fois par article cité ; auto-citations ignorées ;
  - chaque article est rattaché à sa section la plus profonde présente dans le périmètre ;
  - interne = citant et cité dans la même section ; externe = tout le reste.

Ajouts v3 :
  - Contrôle des rattachements par lignée. Chaque citation reçoit un statut :
      exact                  le lien vise la version en vigueur ;
      lignee_posterieure     la version de l'article qui cite a commencé après la version en vigueur
                             de l'article cité : le renvoi a été écrit en connaissant le texte actuel ;
      lignee_meme_contenu    citation antérieure, mais le texte de la version citée ressemble à celui
                             de la version en vigueur (similarité >= seuil) : simple modification ;
      lignee_non_verifiable  citation antérieure, texte absent ou trop court pour comparer ;
      lignee_a_risque        citation antérieure ET texte très différent : le numéro a probablement
                             changé de contenu (réécriture, renumérotation). Par défaut, ces
                             citations restent dans le score et sont seulement SIGNALÉES
                             (nb_citations_a_risque, risky_rows) ; exclude_risky=True les retire.
    La similarité est un indice de Jaccard sur les mots (>= 3 lettres), estimé par MinHash.
    Limite connue : les liens DILA visent souvent la toute première version de l'article cité ;
    un article réécrit progressivement sans changer d'objet peut donc sortir « à risque ».
    C'est pourquoi l'exclusion n'est pas activée par défaut.
  - Diagnostic des liens : comptes par niveau (article / texte), type, sens, état de la source,
    nature de la source et de la cible ; réciprocité (lien rangé des deux côtés ou d'un seul).
  - Visas des textes réglementaires : articles de code visés (« Vu le code …, notamment son
    article … »), titre « pris pour l'application de », et part déjà captée par les liens d'article.
"""
from __future__ import annotations

import re
import sys
import tarfile
import unicodedata
import xml.etree.ElementTree as ET
import zlib
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Set, Tuple

try:
    import numpy as np
except ImportError:  # sans numpy : pas de similarité, les citations antérieures sont « non vérifiables »
    np = None

ACTIVE_ETATS = frozenset({"VIGUEUR", "ABROGE_DIFF"})
DEFAULT_LINK_TYPES = frozenset({"CITATION", "APPLICATION"})
DEFAULT_SIMILARITY_THRESHOLD = 0.30
SURE_STATUSES = ("exact", "lignee_posterieure", "lignee_meme_contenu", "lignee_non_verifiable")
STATUS_RANK = {"exact": 4, "lignee_posterieure": 3, "lignee_meme_contenu": 2,
               "lignee_non_verifiable": 1, "lignee_a_risque": 0}
_N_PERM = 64
_P = (1 << 31) - 1
if np is not None:
    _rng = np.random.default_rng(20261209)
    _A = _rng.integers(1, _P, _N_PERM, dtype=np.uint64)
    _B = _rng.integers(0, _P, _N_PERM, dtype=np.uint64)

_WORD_RE = re.compile(r"[a-z0-9]{3,}")
_ART_PREFIX_RE = re.compile(r"^(LO|L|R|D|A)(?=[\d*])")
_TITLE_APPLI_RE = re.compile(r"pris(?:e|es|)? pour l'application")
_VISA_NUM_ITEM_RE = re.compile(r"(?:(LO|L|R|D|A)\s*\.?\s*\*?\s*)?(\d{1,4}(?:-\d+){0,5}"
                               r"(?:\s+(?:bis|ter|quater|quinquies|sexies|septies|octies|nonies|decies))?)",
                               re.IGNORECASE)
_VISA_LIST_RE = re.compile(r"\barticles?\s+((?:(?:lo|l|r|d|a)\s*\.?\s*\*?\s*)?\d[\w-]*"
                           r"(?:\s+(?:bis|ter|quater|quinquies|sexies|septies|octies|nonies|decies))?"
                           r"(?:\s*(?:,|\bet\b|\ba\b|\bou\b)\s*(?:(?:lo|l|r|d|a)\s*\.?\s*\*?\s*)?\d[\w-]*"
                           r"(?:\s+(?:bis|ter|quater|quinquies|sexies|septies|octies|nonies|decies))?)*)",
                           re.IGNORECASE)


# ---------------------------------------------------------------------------
# Outils
# ---------------------------------------------------------------------------

def strip_accents_lower(s: object) -> str:
    nfkd = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower().replace("’", "'")


def norm_num(s: object) -> str:
    """Numéro d'article normalisé : majuscules, sans espaces / points / astérisques / degrés."""
    s = str(s or "").upper()
    s = re.sub(r"[\s.*°]+", "", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s


def text_signature(text: str) -> Optional[bytes]:
    """Signature MinHash (64 valeurs) de l'ensemble des mots d'au moins 3 lettres ; None si trop court."""
    if np is None:
        return None
    words = set(_WORD_RE.findall(strip_accents_lower(text)))
    if len(words) < 5:
        return None
    h = np.fromiter((zlib.crc32(w.encode()) for w in words), dtype=np.uint64, count=len(words))
    v = (_A[:, None] * h[None, :] + _B[:, None]) % _P
    return v.min(axis=1).astype(np.uint32).tobytes()


def similarity(s1: Optional[bytes], s2: Optional[bytes]) -> Optional[float]:
    if s1 is None or s2 is None or np is None:
        return None
    return float(np.mean(np.frombuffer(s1, np.uint32) == np.frombuffer(s2, np.uint32)))


def _id_kind(i: str) -> str:
    for p in ("LEGIARTI", "JORFARTI", "LEGITEXT", "JORFTEXT", "LEGISCTA", "JORFSCTA"):
        if i.startswith(p):
            return p
    return "autre" if i else "vide"


def _src_kind(cid: str, num: str) -> str:
    m = _ART_PREFIX_RE.match(norm_num(num))
    return f"{'code' if cid.startswith('LEGITEXT') else 'texte'}:{m.group(1) if m else 'autre'}"


# ---------------------------------------------------------------------------
# Lecture de l'archive
# ---------------------------------------------------------------------------

def iter_legi_records(source: Path, max_articles: Optional[int] = None) -> Iterator[Tuple[str, bytes]]:
    """Itère sur les XML /article/ et /texte/version/ d'une archive .tar.gz (ou d'un dossier)."""
    source = Path(source)
    count = 0
    if source.is_file() and source.name.endswith((".tar.gz", ".tgz")):
        with tarfile.open(source, mode="r|gz") as tar:
            for member in tar:
                if not member.isfile() or not member.name.endswith(".xml"):
                    continue
                if "/article/" in member.name:
                    kind = "article"
                elif "/texte/version/" in member.name:
                    kind = "texte"
                else:
                    continue
                f = tar.extractfile(member)
                if f is None:
                    continue
                yield kind, f.read()
                if kind == "article":
                    count += 1
                    if max_articles and count >= max_articles:
                        return
    elif source.is_dir():
        for xml_file in source.rglob("*.xml"):
            parts = xml_file.parts
            if "article" in parts:
                kind = "article"
            elif "texte" in parts and "version" in parts:
                kind = "texte"
            else:
                continue
            yield kind, xml_file.read_bytes()
            if kind == "article":
                count += 1
                if max_articles and count >= max_articles:
                    return
    else:
        raise FileNotFoundError(f"Source LEGI introuvable : {source}")


# ---------------------------------------------------------------------------
# Structures
# ---------------------------------------------------------------------------

class UnionFind:
    """Regroupe les versions d'un même article (bloc <VERSIONS>)."""

    def __init__(self) -> None:
        self.parent: Dict[str, str] = {}

    def __contains__(self, x: str) -> bool:
        return x in self.parent

    def find(self, x: str) -> str:
        if x not in self.parent:
            self.parent[x] = x
            return x
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            nxt = self.parent[x]
            self.parent[x] = root
            x = nxt
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


class ArticleRecord:
    __slots__ = ("etat", "cid", "leaf", "deepest", "num", "title", "debut")

    def __init__(self, etat: str, cid: str, leaf: str, deepest: str, num: str, title: str, debut: str) -> None:
        self.etat = etat
        self.cid = cid
        self.leaf = leaf
        self.deepest = deepest
        self.num = num
        self.title = title
        self.debut = debut


def _text_title(texte_node: Optional[ET.Element]) -> str:
    if texte_node is None:
        return ""
    title = ""
    titre_node = texte_node.find("./TITRE_TXT")
    if titre_node is not None:
        title = (titre_node.attrib.get("c_titre_court") or titre_node.text or "").strip()
    if not title:
        title = (texte_node.attrib.get("titre_txt") or "").strip()
    return title.rstrip(".").strip()


# ---------------------------------------------------------------------------
# Index de centralité
# ---------------------------------------------------------------------------

class CentralityIndex:
    def __init__(
        self,
        target_sections: Iterable[str],
        link_types: Iterable[str] = DEFAULT_LINK_TYPES,
        similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
        compute_similarity: bool = True,
        collect_diagnostics: bool = True,
        exclude_risky: bool = False,
    ) -> None:
        self.target_sections: Set[str] = set(target_sections)
        # Par défaut, les citations « à risque » restent comptées et sont seulement signalées
        # (risk_in, risky_rows). exclude_risky=True les retire du score.
        self.exclude_risky = exclude_risky
        self.link_types = frozenset(link_types)
        self.similarity_threshold = similarity_threshold
        self.compute_similarity = compute_similarity and np is not None
        self.collect_diagnostics = collect_diagnostics
        self.texte_etats: Dict[str, Set[str]] = defaultdict(set)
        self.articles: Dict[str, ArticleRecord] = {}
        self.sigs: Dict[str, bytes] = {}
        self.uf = UnionFind()
        self.out_links: Dict[str, Tuple[str, ...]] = {}
        self.stats: Counter = Counter()
        # Diagnostics
        self.link_diag: Counter = Counter()
        self.recip: Dict[str, Dict[str, Set[int]]] = defaultdict(lambda: {"source": set(), "cible": set()})
        self.textes_visas: Dict[str, Dict[str, object]] = {}
        # Résultats
        self.active: Set[str] = set()
        self._finalized = False
        self.exact_in: Counter = Counter()
        self.lineage_in: Counter = Counter()     # citations sûres (score)
        self.raw_in: Counter = Counter()         # toutes citations créditées (= v2)
        self.risk_in: Counter = Counter()        # citations à risque (signalées ; exclues si exclude_risky)
        self.status_in: Dict[str, Counter] = defaultdict(Counter)
        self.ext_in: Counter = Counter()
        self.int_in: Counter = Counter()
        self.global_ext_in: Counter = Counter()
        self.global_int_in: Counter = Counter()
        self.citing_texts: Dict[str, Set[str]] = defaultdict(set)
        self.section_ext_texts: Dict[str, Set[str]] = defaultdict(set)
        self.cid_credits: Dict[str, Set[str]] = defaultdict(set)
        self.risky_details: List[Tuple[str, str, str, Optional[float], str, str]] = []
        self.anterior_similarities: List[float] = []

    # -- Passe 1 -------------------------------------------------------------
    def add_record(self, kind: str, xml_bytes: bytes) -> None:
        if kind == "texte":
            self._add_texte(xml_bytes)
        else:
            self._add_article(xml_bytes)

    def _add_texte(self, xml_bytes: bytes) -> None:
        st = self.stats
        try:
            root = ET.fromstring(xml_bytes)
        except ET.ParseError:
            st["texte_erreur_xml"] += 1
            return
        if root.tag != "TEXTE_VERSION":
            st["texte_balise_ignoree"] += 1
            return
        cid = (root.findtext("./META/META_COMMUN/ID") or "").strip()
        cid_chron = (root.findtext("./META/META_SPEC/META_TEXTE_CHRONICLE/CID") or "").strip()
        etat = (root.findtext("./META/META_SPEC/META_TEXTE_VERSION/ETAT") or "").strip()
        key = cid_chron or cid
        if key and etat:
            self.texte_etats[key].add(etat)
            st["textes_versions_lues"] += 1
        else:
            st["texte_sans_etat"] += 1
        if not (self.collect_diagnostics and key):
            return
        nature = (root.findtext("./META/META_COMMUN/NATURE") or "").strip().upper()
        for lien in root.findall("./META/META_SPEC/META_TEXTE_VERSION/LIENS/LIEN"):
            self.link_diag[("texte", (lien.attrib.get("typelien") or "").strip(), lien.attrib.get("sens") or "",
                            "texte", f"texte:{nature or '?'}", _id_kind((lien.attrib.get("id") or "").strip()))] += 1
        if nature.startswith("CODE"):
            return
        titre = (root.findtext("./META/META_SPEC/META_TEXTE_VERSION/TITREFULL")
                 or root.findtext("./META/META_SPEC/META_TEXTE_VERSION/TITRE") or "").strip()
        visas_node = root.find("./VISAS")
        visas = " ".join(" ".join(visas_node.itertext()).split()) if visas_node is not None else ""
        appli = bool(_TITLE_APPLI_RE.search(strip_accents_lower(titre)))
        clauses = []
        if visas:
            st["textes_avec_visas"] += 1
            for cl in re.split(r";|(?=\bVu\b)", visas):
                low = strip_accents_lower(cl)
                if "code" in low and "article" in low and re.search(r"\d", low):
                    clauses.append(low.strip())
        if clauses or appli:
            rec = self.textes_visas.setdefault(key, {"nature": nature, "titre": titre[:300], "appli": False,
                                                     "clauses": []})
            rec["appli"] = bool(rec["appli"]) or appli
            for cl in clauses:
                if cl not in rec["clauses"]:
                    rec["clauses"].append(cl)

    def _add_article(self, xml_bytes: bytes) -> None:
        st = self.stats
        try:
            root = ET.fromstring(xml_bytes)
        except ET.ParseError:
            st["article_erreur_xml"] += 1
            return
        if root.tag != "ARTICLE":
            st["article_balise_ignoree"] += 1
            return
        art_id = (root.findtext("./META/META_COMMUN/ID") or "").strip()
        if not art_id:
            st["article_sans_id"] += 1
            return
        meta = "./META/META_SPEC/META_ARTICLE/"
        etat = (root.findtext(meta + "ETAT") or "INCONNU").strip() or "INCONNU"
        num = (root.findtext(meta + "NUM") or "").strip()
        debut = (root.findtext(meta + "DATE_DEBUT") or "").strip()
        texte_node = root.find("./CONTEXTE/TEXTE")
        cid = (texte_node.attrib.get("cid", "") if texte_node is not None else "").strip()
        title = _text_title(texte_node)

        tms = [(tm.attrib.get("id") or "").strip() for tm in root.findall("./CONTEXTE//TITRE_TM")]
        tms = [t for t in tms if t]
        deepest = tms[-1] if tms else ""
        leaf = ""
        for sid in reversed(tms):
            if sid in self.target_sections:
                leaf = sid
                break

        version_ids = [(la.attrib.get("id") or "").strip() for la in root.findall("./VERSIONS/VERSION/LIEN_ART")]
        active_etat = etat in ACTIVE_ETATS
        cited: List[str] = []
        seen: Set[str] = set()
        skind = _src_kind(cid, num) if self.collect_diagnostics else ""
        for lien in root.findall("./LIENS/LIEN"):
            sens = lien.attrib.get("sens") or ""
            typelien = (lien.attrib.get("typelien") or "").strip()
            tgt = (lien.attrib.get("id") or "").strip()
            if self.collect_diagnostics:
                self.link_diag[("article", typelien, sens, "actif" if active_etat else "inactif", skind,
                                _id_kind(tgt))] += 1
                if tgt.startswith("LEGIARTI") and (typelien in self.link_types or "APPLI" in typelien
                                                   or typelien == "CITATION"):
                    side = self.recip[typelien]
                    if sens == "source":
                        side["source"].add(hash((art_id, tgt)))
                    elif sens == "cible":
                        side["cible"].add(hash((tgt, art_id)))
            if not active_etat or sens != "source" or typelien not in self.link_types:
                continue
            if not tgt.startswith("LEGIARTI") or tgt in seen:
                continue
            seen.add(tgt)
            cited.append(tgt)
            st[f"liens_lus_{typelien}"] += 1

        if art_id in self.articles:
            st["articles_en_double"] += 1
        self.articles[art_id] = ArticleRecord(sys.intern(etat), sys.intern(cid), sys.intern(leaf),
                                              sys.intern(deepest), num, sys.intern(title), sys.intern(debut))
        if self.compute_similarity:
            contenu = root.find("./BLOC_TEXTUEL/CONTENU")
            sig = text_signature("".join(contenu.itertext())) if contenu is not None else None
            if sig is not None:
                self.sigs[art_id] = sig
        self.uf.find(art_id)
        for vid in version_ids:
            if vid.startswith("LEGIARTI"):
                self.uf.union(art_id, vid)
        if cited:
            prev = self.out_links.get(art_id)
            self.out_links[art_id] = tuple(dict.fromkeys((prev or ()) + tuple(cited)))
        st["articles_lus"] += 1

    # -- Statut ----------------------------------------------------------------
    def is_parent_active(self, cid: str) -> bool:
        etats = self.texte_etats.get(cid)
        if not etats:
            return True
        return bool(etats & ACTIVE_ETATS)

    def _is_active_rec(self, rec: ArticleRecord) -> bool:
        return rec.etat in ACTIVE_ETATS and self.is_parent_active(rec.cid)

    def _lineage_status(self, src: str, tgt: str, c: str) -> Tuple[str, Optional[float]]:
        arts = self.articles
        sd, cd = arts[src].debut, arts[c].debut
        if sd and cd and sd >= cd:
            return "lignee_posterieure", None
        sim = similarity(self.sigs.get(tgt), self.sigs.get(c))
        if sim is None:
            return "lignee_non_verifiable", None
        return ("lignee_meme_contenu" if sim >= self.similarity_threshold else "lignee_a_risque"), sim

    # -- Passe 2 ---------------------------------------------------------------
    def finalize(self) -> None:
        arts = self.articles
        self.active = {a for a, r in arts.items() if self._is_active_rec(r)}
        self.stats["articles_actifs"] = len(self.active)
        self.stats["articles_actifs_exclus_texte_mort"] = sum(
            1 for r in arts.values() if r.etat in ACTIVE_ETATS and not self.is_parent_active(r.cid))

        canonical: Dict[str, str] = {}
        for a in self.active:
            root = self.uf.find(a)
            cur = canonical.get(root)
            if cur is None or (arts[a].etat == "VIGUEUR", a) > (arts[cur].etat == "VIGUEUR", cur):
                canonical[root] = a
        self.canonical = canonical
        self.stats["lignees_actives"] = len(canonical)

        uf = self.uf
        for src, tgts in self.out_links.items():
            if src not in self.active:
                self.stats["liens_ignores_source_non_active"] += len(tgts)
                continue
            src_rec = arts[src]
            src_root = uf.find(src)
            best: Dict[str, Tuple[int, str, str, Optional[float]]] = {}
            for tgt in tgts:
                self.stats["liens_examines"] += 1
                exact = tgt in self.active
                if exact:
                    c: Optional[str] = tgt
                else:
                    c = canonical.get(uf.find(tgt)) if tgt in uf else None
                    if c is None:
                        self.stats["liens_vers_lignee_morte" if tgt in arts else "liens_vers_id_absent"] += 1
                        continue
                if uf.find(c) == src_root:
                    self.stats["auto_citations_ignorees"] += 1
                    continue
                if exact:
                    self.exact_in[tgt] += 1
                    status, sim = "exact", None
                else:
                    self.stats["liens_resolus_par_lignee"] += 1
                    status, sim = self._lineage_status(src, tgt, c)
                rank = STATUS_RANK[status]
                if c in best:
                    self.stats["doublons_meme_article_cite"] += 1
                    if rank <= best[c][0]:
                        continue
                best[c] = (rank, status, tgt, sim)

            for c, (_, status, tgt, sim) in best.items():
                if sim is not None and len(self.anterior_similarities) < 2_000_000:
                    self.anterior_similarities.append(sim)
                self.raw_in[c] += 1
                self.status_in[status][c] += 1
                self.stats[f"citations_{status}"] += 1
                self.cid_credits[src_rec.cid].add(c)
                if status == "lignee_a_risque":
                    self.risk_in[c] += 1
                    if len(self.risky_details) < 1_000_000:
                        self.risky_details.append((src, tgt, c, sim, src_rec.debut, arts[c].debut))
                    if self.exclude_risky:
                        continue
                self.lineage_in[c] += 1
                self.citing_texts[c].add(src_rec.cid)
                c_rec = arts[c]
                if src_rec.leaf and src_rec.leaf == c_rec.leaf:
                    self.int_in[c] += 1
                else:
                    self.ext_in[c] += 1
                    if c_rec.leaf:
                        self.section_ext_texts[c_rec.leaf].add(src_rec.cid)
                if src_rec.deepest and src_rec.deepest == c_rec.deepest:
                    self.global_int_in[c] += 1
                else:
                    self.global_ext_in[c] += 1
        self.stats["citations_creditees"] = sum(self.lineage_in.values())
        self.stats["citations_brutes"] = sum(self.raw_in.values())
        self.stats["citations_a_risque"] = sum(self.risk_in.values())
        self.stats["citations_a_risque_exclues"] = sum(self.risk_in.values()) if self.exclude_risky else 0
        self._finalized = True

    # -- Sorties ---------------------------------------------------------------
    def _check(self) -> None:
        if not self._finalized:
            raise RuntimeError("Appeler finalize() avant de lire les résultats.")

    def section_stats(self, sections: Optional[Iterable[str]] = None) -> Dict[str, Dict[str, int]]:
        """Totaux par section du périmètre (rattachement à la section la plus profonde)."""
        self._check()
        mapped: Dict[str, List[str]] = defaultdict(list)
        for a in self.active:
            leaf = self.articles[a].leaf
            if leaf:
                mapped[leaf].append(a)
        out: Dict[str, Dict[str, int]] = {}
        for sid in (sections if sections is not None else self.target_sections):
            arts = mapped.get(sid, [])
            exts = [self.ext_in.get(a, 0) for a in arts]
            out[sid] = {
                "nb_articles_mappes": len(arts),
                "citations_externes_total": sum(exts),
                "citations_externes_max": max(exts) if exts else 0,
                "citations_internes_total": sum(self.int_in.get(a, 0) for a in arts),
                "textes_citants_externes": len(self.section_ext_texts.get(sid, ())),
                "citations_a_risque_total": sum(self.risk_in.get(a, 0) for a in arts),
            }
        return out

    def global_section_index(self) -> Dict[str, Dict[str, int]]:
        """Totaux pour toutes les sections de la base (section la plus profonde de chaque article)."""
        self._check()
        mapped: Dict[str, List[str]] = defaultdict(list)
        for a in self.active:
            d = self.articles[a].deepest
            if d:
                mapped[d].append(a)
        out: Dict[str, Dict[str, int]] = {}
        for sid, arts in mapped.items():
            exts = [self.global_ext_in.get(a, 0) for a in arts]
            out[sid] = {
                "nb_articles_mappes": len(arts),
                "citations_externes_total": sum(exts),
                "citations_externes_max": max(exts) if exts else 0,
                "citations_internes_total": sum(self.global_int_in.get(a, 0) for a in arts),
            }
        return out

    def article_rows(self, only_cited: bool = True) -> List[Dict[str, object]]:
        """Une ligne par article en vigueur (par défaut : seulement ceux qui reçoivent au moins une citation)."""
        self._check()
        rows: List[Dict[str, object]] = []
        for a in self.active:
            if only_cited and self.raw_in.get(a, 0) == 0 and self.exact_in.get(a, 0) == 0:
                continue
            r = self.articles[a]
            rows.append({
                "article_id": a,
                "code_id": r.cid,
                "code_title": r.title,
                "num": r.num,
                "etat": r.etat,
                "date_debut": r.debut,
                "section_id": r.leaf,
                "nb_citations_entrantes": self.lineage_in.get(a, 0),
                "nb_citations_exactes": self.status_in["exact"].get(a, 0),
                "nb_citations_lignee_posterieure": self.status_in["lignee_posterieure"].get(a, 0),
                "nb_citations_lignee_meme_contenu": self.status_in["lignee_meme_contenu"].get(a, 0),
                "nb_citations_lignee_non_verifiable": self.status_in["lignee_non_verifiable"].get(a, 0),
                "nb_citations_a_risque": self.risk_in.get(a, 0),
                "nb_citations_brutes": self.raw_in.get(a, 0),
                "nb_citations_externes": self.ext_in.get(a, 0),
                "nb_citations_internes": self.int_in.get(a, 0),
                "nb_textes_citants": len(self.citing_texts.get(a, ())),
            })
        return rows

    def risky_rows(self) -> List[Dict[str, object]]:
        """Détail des citations à risque (exclues du score)."""
        self._check()
        arts = self.articles
        out = []
        for src, tgt, c, sim, sdeb, cdeb in self.risky_details:
            s, cr = arts[src], arts[c]
            out.append({
                "source_id": src, "source_code": s.title, "source_num": s.num, "source_date_debut": sdeb,
                "version_citee_id": tgt, "version_citee_num": arts[tgt].num if tgt in arts else "",
                "cible_id": c, "cible_code": cr.title, "cible_num": cr.num, "cible_date_debut": cdeb,
                "similarite": sim,
            })
        return out

    # -- Diagnostics -----------------------------------------------------------
    def link_diagnostic_rows(self) -> List[Dict[str, object]]:
        keys = ("niveau", "typelien", "sens", "etat_source", "nature_source", "nature_cible")
        return [dict(zip(keys, k), nb_liens=v) for k, v in self.link_diag.most_common()]

    def reciprocity_rows(self) -> List[Dict[str, object]]:
        rows = []
        for typelien, sides in sorted(self.recip.items()):
            s, c = sides["source"], sides["cible"]
            both = len(s & c)
            union = len(s | c)
            rows.append({
                "typelien": typelien, "paires_cote_citant": len(s), "paires_cote_cite": len(c),
                "paires_des_deux_cotes": both, "paires_total": union,
                "part_cote_citant_seul": (len(s) - both) / union if union else 0.0,
                "part_cote_cite_seul": (len(c) - both) / union if union else 0.0,
            })
        return rows

    def visa_relations(self) -> Tuple[List[Dict[str, object]], Dict[str, object]]:
        """Articles de code visés par les visas des textes réglementaires en vigueur."""
        self._check()
        arts = self.articles
        # Libellés de codes -> cid (titre complet, puis forme courte si elle est univoque)
        titles: Dict[str, Counter] = defaultdict(Counter)
        for a in self.active:
            r = arts[a]
            if r.cid.startswith("LEGITEXT") and r.title:
                titles[r.cid][strip_accents_lower(r.title)] += 1
        full: Dict[str, str] = {}
        short: Dict[str, Set[str]] = defaultdict(set)
        for cid, cnt in titles.items():
            t = cnt.most_common(1)[0][0]
            if not t.startswith("code"):
                continue
            full[t] = cid
            short[re.sub(r"\s*\(.*?\)", "", t.split(",")[0]).strip()].add(cid)
        labels = dict(full)
        for t, cids in short.items():
            if len(cids) == 1 and t not in labels:
                labels[t] = next(iter(cids))
        ordered = sorted(labels, key=len, reverse=True)
        by_num: Dict[Tuple[str, str], str] = {}
        for a in self.active:
            r = arts[a]
            if r.cid.startswith("LEGITEXT"):
                k = (r.cid, norm_num(r.num))
                cur = by_num.get(k)
                if cur is None or (r.etat == "VIGUEUR", a) > (arts[cur].etat == "VIGUEUR", cur):
                    by_num[k] = a

        rows: List[Dict[str, object]] = []
        n_txt = Counter()
        for tcid, rec in self.textes_visas.items():
            if not self.is_parent_active(tcid):
                continue
            n_txt["textes_reglementaires_actifs_retenus"] += 1
            if rec["appli"]:
                n_txt["textes_pris_pour_application"] += 1
            seen: Set[str] = set()
            for clause in rec["clauses"]:
                code_cid = next((labels[t] for t in ordered if t in clause), None)
                if code_cid is None:
                    continue
                for m in _VISA_LIST_RE.finditer(clause):
                    for item in _VISA_NUM_ITEM_RE.finditer(m.group(1)):
                        num = norm_num((item.group(1) or "") + item.group(2))
                        art = by_num.get((code_cid, num))
                        if art is None or art in seen:
                            continue
                        seen.add(art)
                        rows.append({
                            "texte_cid": tcid, "texte_nature": rec["nature"], "texte_titre": rec["titre"],
                            "pris_pour_application": bool(rec["appli"]), "code_cid": code_cid,
                            "code_titre": arts[art].title, "num": arts[art].num, "article_id": art,
                            "deja_lie_par_un_article": art in self.cid_credits.get(tcid, ()),
                        })
            if seen:
                n_txt["textes_avec_article_de_code_vise"] += 1
        summary: Dict[str, object] = dict(n_txt)
        summary["relations_visas"] = len(rows)
        summary["relations_deja_liees_par_un_article"] = sum(1 for r in rows if r["deja_lie_par_un_article"])
        return rows, summary


def build_index(
    source: Path,
    target_sections: Iterable[str],
    link_types: Iterable[str] = DEFAULT_LINK_TYPES,
    max_articles: Optional[int] = None,
    progress_every: int = 100_000,
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    compute_similarity: bool = True,
    collect_diagnostics: bool = True,
    exclude_risky: bool = False,
) -> CentralityIndex:
    idx = CentralityIndex(target_sections, link_types, similarity_threshold=similarity_threshold,
                          compute_similarity=compute_similarity, collect_diagnostics=collect_diagnostics,
                          exclude_risky=exclude_risky)
    next_report = progress_every
    for kind, xml_bytes in iter_legi_records(Path(source), max_articles=max_articles):
        idx.add_record(kind, xml_bytes)
        if progress_every and idx.stats["articles_lus"] >= next_report:
            print(f"  {idx.stats['articles_lus']:,} articles lus...", flush=True)
            next_report += progress_every
    idx.finalize()
    return idx
