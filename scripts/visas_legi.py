#!/usr/bin/env python3
"""
Visas des textes réglementaires LEGI : quels articles de code chaque décret ou arrêté en vigueur vise.

Pourquoi : dans LEGI, la base légale d'un décret ou d'un arrêté figure dans ses visas
(« Vu le code de l'environnement, notamment ses articles L. 414-1 et R. 414-1 ; »), qui ne
portent aucun lien d'article. Les liens `APPLICATION` entre articles sont quasi inexistants
(424 dans l'archive du 8 novembre 2026, dont une quinzaine exploitables) : le lien APPLICATION
relie des textes et vise la loi publiée au JO, pas l'article de code consolidé. Sur cette même
archive, 46 481 décrets et arrêtés en vigueur visent des articles de code (133 728 relations),
dont 7,7 % seulement sont doublées d'un lien entre articles.

Ce module lit uniquement les fichiers `/texte/version/` de l'archive (passe légère, sans index
des articles), garde les textes réglementaires en vigueur et extrait les articles de code visés
avec l'extracteur de renvois déjà utilisé par le linter (`legi_advanced_audit`), pour obtenir les
mêmes clés `(code_slug, norm_num)` que `db/legi_vigueur_cache.json`.

Usage :
    python scripts/visas_legi.py --tar extracted/Freemium_legi_global_*.tar.gz \\
        --output db/legi_visas_relations.json
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
import tarfile
import time
from typing import Iterable, Iterator
import xml.etree.ElementTree as ET

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.codes import CODES
from scripts.audit_jurisprudence import build_code_alias_matcher, strip_accents_lower
from scripts.legi_advanced_audit import _extract_article_citations

DEFAULT_OUTPUT = PROJECT_ROOT / "db" / "legi_visas_relations.json"
ACTIVE_TEXT_ETATS = frozenset({"VIGUEUR", "ABROGE_DIFF"})
# Natures retenues ; seuls DECRET et ORDONNANCE comptent comme « décret d'application » dans
# l'audit des décrets manquants (un arrêté peut appliquer un décret plutôt que la loi).
REGULATORY_NATURES = frozenset({"DECRET", "ARRETE", "ORDONNANCE", "DECRET_LOI", "DELIBERATION", "DECISION"})
DECREE_NATURES = frozenset({"DECRET", "ORDONNANCE", "DECRET_LOI"})

_TITLE_APPLI_RE = re.compile(r"pris(?:e|es)?\s+(?:pour\s+l'application|en\s+application)\s+d")
# « R. 414-1 à R. 414-7 » : l'extracteur de renvois ne gère pas les plages ; on garde les bornes.
_RANGE_RE = re.compile(r"(\d[\w-]*)\s+à\s+(?=(?:LO|L|R|D|A)?\s*\.?\s*\*?\s*\d)", re.IGNORECASE)
_VU_SPLIT_RE = re.compile(r";|(?=\bVu\b)")
_SENTINEL_SLUG = "__visa__"

_MATCHER_CACHE: dict[str, object] = {}


def _matcher():
    """Motifs de noms de codes (tous les codes de pipeline.codes), construits une seule fois."""
    if "m" not in _MATCHER_CACHE:
        (fw, rv, tail), alias = build_code_alias_matcher(set(CODES))
        _MATCHER_CACHE["m"] = (fw, rv, tail, alias)
    return _MATCHER_CACHE["m"]


def split_visa_clauses(visas_text: str) -> list[str]:
    """Découpe le bloc des visas en clauses (« Vu … ; »), espaces normalisés."""
    text = " ".join((visas_text or "").split())
    return [c.strip() for c in _VU_SPLIT_RE.split(text) if c and c.strip()]


def articles_vises(clause: str) -> list[tuple[str, str]]:
    """
    Articles de code visés par une clause, en clés `(code_slug, norm_num)`.
    Ex. « Vu le code du travail, notamment son article L. 6113-1 » -> [("code_travail", "L6113-1")].
    """
    low = strip_accents_lower(clause)
    if "code" not in low or "article" not in low or not re.search(r"\d", low):
        return []
    fw, rv, tail, alias = _matcher()
    text = _RANGE_RE.sub(r"\1 et ", clause)
    pseudo = {"code_slug": _SENTINEL_SLUG, "norm_num": "", "text": text}
    out: list[tuple[str, str]] = []
    for c in _extract_article_citations(
        pseudo, forward_pat=fw, reverse_pat=rv, code_tail_pat=tail, alias_to_slug=alias, prefixed_codes=set()
    ):
        if c["tgt_code"] == _SENTINEL_SLUG or not c["tgt_norm"]:
            continue
        key = (c["tgt_code"], c["tgt_norm"])
        if key not in out:
            out.append(key)
    return out


def parse_texte_version(xml_bytes: bytes) -> dict | None:
    """Métadonnées et visas d'un fichier TEXTE_VERSION ; None si illisible ou sans intérêt."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    if root.tag != "TEXTE_VERSION":
        return None
    nature = (root.findtext("./META/META_COMMUN/NATURE") or "").strip().upper()
    if nature not in REGULATORY_NATURES:
        return None
    version_id = (root.findtext("./META/META_COMMUN/ID") or "").strip()
    cid = (root.findtext("./META/META_SPEC/META_TEXTE_CHRONICLE/CID") or "").strip() or version_id
    etat = (root.findtext("./META/META_SPEC/META_TEXTE_VERSION/ETAT") or "").strip().upper()
    titre = (
        root.findtext("./META/META_SPEC/META_TEXTE_VERSION/TITREFULL")
        or root.findtext("./META/META_SPEC/META_TEXTE_VERSION/TITRE")
        or ""
    ).strip()
    visas_node = root.find("./VISAS")
    visas = " ".join(" ".join(visas_node.itertext()).split()) if visas_node is not None else ""
    return {
        "texte_cid": cid,
        "version_id": version_id,
        "nature": nature,
        "etat": etat,
        "titre": " ".join(titre.split())[:300],
        "pris_pour_application": bool(_TITLE_APPLI_RE.search(strip_accents_lower(titre))),
        "visas": visas,
    }


def iter_texte_versions(tar_path: Path) -> Iterator[bytes]:
    """Contenu des fichiers `/texte/version/*.xml` d'une archive LEGI .tar.gz (lecture en flux)."""
    with tarfile.open(tar_path, mode="r|gz") as tar:
        for member in tar:
            if not member.isfile() or not member.name.endswith(".xml") or "/texte/version/" not in member.name:
                continue
            f = tar.extractfile(member)
            if f is not None:
                yield f.read()


def build_visa_relations(xml_documents: Iterable[bytes]) -> tuple[list[dict], dict]:
    """
    Relations (texte réglementaire en vigueur -> article de code visé), dédoublonnées par
    (texte_cid, code_slug, norm_num). Un texte compte comme en vigueur si l'une de ses versions l'est ;
    seuls les visas des versions en vigueur sont retenus.
    """
    stats: Counter = Counter()
    textes: dict[str, dict] = {}
    for xml_bytes in xml_documents:
        stats["versions_lues"] += 1
        rec = parse_texte_version(xml_bytes)
        if rec is None:
            continue
        stats["versions_reglementaires"] += 1
        t = textes.setdefault(
            rec["texte_cid"],
            {"nature": rec["nature"], "titre": rec["titre"], "actif": False, "appli": False, "cles": {}},
        )
        actif = rec["etat"] in ACTIVE_TEXT_ETATS
        t["actif"] = t["actif"] or actif
        t["appli"] = t["appli"] or rec["pris_pour_application"]
        if not actif:  # visas d'une version abrogée ou modifiée : historique, non retenus
            continue
        t["titre"] = rec["titre"] or t["titre"]
        for clause in split_visa_clauses(rec["visas"]):
            for key in articles_vises(clause):
                t["cles"].setdefault(key, clause[:240])

    relations: list[dict] = []
    for cid, t in textes.items():
        if not t["actif"]:
            continue
        stats["textes_reglementaires_actifs"] += 1
        if t["cles"]:
            stats["textes_visant_un_article_de_code"] += 1
        for (slug, norm), clause in t["cles"].items():
            relations.append({
                "texte_cid": cid,
                "texte_nature": t["nature"],
                "texte_titre": t["titre"],
                "pris_pour_application": t["appli"],
                "code_slug": slug,
                "norm_num": norm,
                "clause": clause,
            })
    stats["relations"] = len(relations)
    stats["articles_vises"] = len({(r["code_slug"], r["norm_num"]) for r in relations})
    return relations, dict(stats)


def extract_visa_relations(tar_path: Path, progress_every: int = 50_000) -> tuple[list[dict], dict]:
    """Passe légère sur l'archive : uniquement les fichiers TEXTE_VERSION."""
    t0 = time.time()

    def _docs():
        for i, doc in enumerate(iter_texte_versions(tar_path), 1):
            if progress_every and i % progress_every == 0:
                print(f"  [VISAS] {i:,} versions de textes lues...", flush=True)
            yield doc

    relations, stats = build_visa_relations(_docs())
    stats["duree_s"] = round(time.time() - t0, 1)
    return relations, stats


def save_visa_relations(relations: list[dict], stats: dict, output: Path, *, archive: str = "") -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {"_meta": {"format": 1, "archive": archive, "stats": stats}, "relations": relations}
    output.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def load_visas_index(path: Path) -> dict[tuple[str, str], dict]:
    """
    Index `(code_slug, norm_num) -> {"decrets", "arretes", "autres", "exemples"}` à partir du JSON
    produit par ce module. Les compteurs sont des nombres de textes distincts.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    relations = data["relations"] if isinstance(data, dict) else data
    index: dict[tuple[str, str], dict] = defaultdict(lambda: {"decrets": 0, "arretes": 0, "autres": 0, "exemples": []})
    seen: set[tuple[str, str, str]] = set()
    for r in relations:
        key = (r["code_slug"], r["norm_num"])
        if (key[0], key[1], r["texte_cid"]) in seen:
            continue
        seen.add((key[0], key[1], r["texte_cid"]))
        entry = index[key]
        nature = (r.get("texte_nature") or "").upper()
        if nature in DECREE_NATURES:
            entry["decrets"] += 1
        elif nature == "ARRETE":
            entry["arretes"] += 1
        else:
            entry["autres"] += 1
        if len(entry["exemples"]) < 3:
            entry["exemples"].append(r.get("texte_titre") or r["texte_cid"])
    return dict(index)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Articles de code visés par les décrets et arrêtés en vigueur (LEGI).")
    parser.add_argument("--tar", type=Path, required=True, help="Archive Freemium_legi_global_*.tar.gz")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    relations, stats = extract_visa_relations(args.tar)
    save_visa_relations(relations, stats, args.output, archive=args.tar.name)
    print(f"[VISAS] {stats} -> {args.output}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
