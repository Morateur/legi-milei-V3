#!/usr/bin/env python3
"""
Audit de centralité juridique (graphe de citations LEGI) sur `classifications_v2.csv`.

Contribution originale : Morateur (`Morateur/legi-milei-V3`, commit ef60049),
adaptée sans dépendance `pandas` avec option de mise en cache de l'index des citations
(`--save-index` / `--index`) et intégration directe dans la base SQLite (`--update-db`).

Lit l'archive officielle LEGI (.tar.gz) en streaming séquentiel (mode `r|gz`),
filtre strictement sur les articles en vigueur (`ETAT == VIGUEUR`) et les liens
sortants (`sens == "cible"`), puis agrège par section (mapping feuille uniquement) :
  - `citations_internes_total` : citations provenant d'un autre article de la MÊME section
    (sans impact en cas d'abrogation de tout le bloc) ;
  - `citations_externes_total` : citations provenant d'une AUTRE section ou d'un AUTRE code / loi
    (risque de renvois cassés en cascade).
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import sqlite3
import sys
import tarfile
import xml.etree.ElementTree as ET

CITATION_TYPES = {"CITATION", "CODIFICATION", "APPLICATION"}
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = PROJECT_ROOT / "db" / "legi_milei_v2.sqlite"


def compute_centrality(
    tar_path: Path,
    target_section_ids: set[str],
    *,
    save_global_index: Path | None = None,
) -> tuple[dict[str, set[str]], Counter, Counter]:
    """
    Une seule passe streaming sur l'archive .tar.gz :
    - Si l'article citant est hors périmètre (non mappé à target_section_ids),
      ses liens sortants alimentent directement `external_in` (garanti externe).
    - S'il est dans le périmètre, on stocke les arêtes `(src_section, tgt_art)`
      pour les ventiler en interne vs externe une fois le mapping complet connu.
    """
    article_to_section: dict[str, str] = {}
    section_to_articles: dict[str, set[str]] = defaultdict(set)
    external_in: Counter = Counter()
    internal_in: Counter = Counter()
    scoped_edges: list[tuple[str, str]] = []

    # Si demandé, on collecte aussi l'index complet (art_id -> (leaf_scta, [cit_targets]))
    # pour pouvoir recalculer la centralité en <1s lors de l'ajout de nouveaux codes !
    global_in_all: Counter = Counter()
    article_leaf_all: dict[str, str] = {}
    all_edges_by_target_scta_needed = save_global_index is not None
    all_edges: list[tuple[str, str]] = []

    vigueur_count = 0

    with tarfile.open(tar_path, "r|gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = member.name
            if not (
                name.endswith(".xml")
                and "LEGIARTI" in name
                and "code_et_TNC_en_vigueur" in name
            ):
                continue

            f = tar.extractfile(member)
            if f is None:
                continue

            try:
                root = ET.fromstring(f.read())
            except ET.ParseError:
                continue

            if root.findtext(".//META_ARTICLE/ETAT") != "VIGUEUR":
                continue

            vigueur_count += 1
            art_id = root.findtext(".//META_COMMUN/ID")
            if not art_id:
                continue

            tms = root.findall(".//CONTEXTE//TITRE_TM")
            deepest_scta = tms[-1].attrib.get("id", "") if tms else ""
            if all_edges_by_target_scta_needed and deepest_scta:
                article_leaf_all[art_id] = deepest_scta

            # Mapping feuille uniquement : TITRE_TM le plus profond présent dans le CSV
            leaf_scta: str | None = None
            for tm in reversed(tms):
                scta_id = tm.attrib.get("id", "")
                if scta_id in target_section_ids:
                    leaf_scta = scta_id
                    break

            if leaf_scta is not None:
                article_to_section[art_id] = leaf_scta
                section_to_articles[leaf_scta].add(art_id)

            for lien in root.findall(".//LIENS/LIEN"):
                if (
                    lien.attrib.get("sens") == "cible"
                    and lien.attrib.get("typelien") in CITATION_TYPES
                ):
                    cid_cible = lien.attrib.get("id", "")
                    if cid_cible.startswith("LEGIARTI"):
                        if all_edges_by_target_scta_needed:
                            global_in_all[cid_cible] += 1
                            if deepest_scta:
                                all_edges.append((deepest_scta, cid_cible))
                        if leaf_scta is None:
                            external_in[cid_cible] += 1
                        else:
                            scoped_edges.append((leaf_scta, cid_cible))

    # Ventilation interne vs externe sur le périmètre cible
    for src_scta, tgt_art in scoped_edges:
        tgt_scta = article_to_section.get(tgt_art)
        if tgt_scta is None:
            continue
        if src_scta == tgt_scta:
            internal_in[tgt_art] += 1
        else:
            external_in[tgt_art] += 1

    print(f"Articles VIGUEUR scannés : {vigueur_count:,}", flush=True)
    print(f"Articles mappés (feuille) : {len(article_to_section):,}", flush=True)

    if save_global_index is not None:
        # Calcule les stats pré-agrégées pour TOUTES les sections feuilles de toute la base LEGI
        scta_to_arts_all: dict[str, list[str]] = defaultdict(list)
        for aid, scta in article_leaf_all.items():
            scta_to_arts_all[scta].append(aid)
        int_all: Counter = Counter()
        for src_scta, tgt_art in all_edges:
            if article_leaf_all.get(tgt_art) == src_scta:
                int_all[tgt_art] += 1
        index_by_section: dict[str, dict[str, int]] = {}
        for scta, arts in scta_to_arts_all.items():
            exts = [max(0, global_in_all.get(a, 0) - int_all.get(a, 0)) for a in arts]
            ints = [int_all.get(a, 0) for a in arts]
            index_by_section[scta] = {
                "nb_articles_mappes": len(arts),
                "citations_externes_total": sum(exts),
                "citations_externes_max": max(exts) if exts else 0,
                "citations_internes_total": sum(ints),
            }
        save_global_index.parent.mkdir(parents=True, exist_ok=True)
        save_global_index.write_text(
            json.dumps(index_by_section, separators=(",", ":")), encoding="utf-8"
        )
        print(
            f"Index global de centralité sauvegardé ({len(index_by_section):,} sections) -> {save_global_index}",
            flush=True,
        )

    return section_to_articles, internal_in, external_in


def apply_centrality_to_db(stats_by_section: dict[str, dict[str, int]], db_path: Path = DEFAULT_DB) -> int:
    if not db_path.exists():
        return 0
    conn = sqlite3.connect(db_path)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(sections)").fetchall()}
        for col in ("citations_externes_total", "citations_externes_max", "citations_internes_total"):
            if col not in cols:
                conn.execute(f"ALTER TABLE sections ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
        updated = 0
        for scta_id, st in stats_by_section.items():
            cur = conn.execute(
                "UPDATE sections SET citations_externes_total=?, citations_externes_max=?, citations_internes_total=? "
                "WHERE section_id=?",
                (
                    int(st["citations_externes_total"]),
                    int(st["citations_externes_max"]),
                    int(st["citations_internes_total"]),
                    scta_id,
                ),
            )
            updated += cur.rowcount
        conn.commit()
        return updated
    finally:
        conn.close()


def run_audit(
    classifications_csv: Path,
    *,
    tar_path: Path | None = None,
    index_path: Path | None = None,
    save_index: Path | None = None,
    output_csv: Path | None = None,
    update_db: Path | None = None,
) -> dict:
    with classifications_csv.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    target_sections = {r["section_id"] for r in rows if r.get("section_id")}

    stats_by_section: dict[str, dict[str, int]] = {}
    if index_path is not None and index_path.exists():
        full_idx = json.loads(index_path.read_text(encoding="utf-8"))
        for sid in target_sections:
            if sid in full_idx:
                stats_by_section[sid] = full_idx[sid]
    elif tar_path is not None:
        s_to_a, internal_in, external_in = compute_centrality(
            tar_path, target_sections, save_global_index=save_index
        )
        for scta_id, arts in s_to_a.items():
            exts = [external_in.get(a, 0) for a in arts]
            ints = [internal_in.get(a, 0) for a in arts]
            stats_by_section[scta_id] = {
                "nb_articles_mappes": len(arts),
                "citations_externes_total": sum(exts),
                "citations_externes_max": max(exts) if exts else 0,
                "citations_internes_total": sum(ints),
            }
    else:
        raise ValueError("Précisez --tar <archive.tar.gz> ou --index <legi_centrality_index.json>.")

    enriched: list[dict] = []
    risky_suppr: list[dict] = []
    total_suppr = 0
    for r in rows:
        sid = r["section_id"]
        st = stats_by_section.get(
            sid,
            {
                "nb_articles_mappes": 0,
                "citations_externes_total": 0,
                "citations_externes_max": 0,
                "citations_internes_total": 0,
            },
        )
        out_r = dict(r)
        out_r["nb_articles_mappes"] = st["nb_articles_mappes"]
        out_r["citations_externes_total"] = st["citations_externes_total"]
        out_r["citations_externes_max"] = st["citations_externes_max"]
        out_r["citations_internes_total"] = st["citations_internes_total"]
        enriched.append(out_r)
        if r.get("categorie") == "A_SUPPRIMER":
            total_suppr += 1
            if st["citations_externes_total"] > 0:
                risky_suppr.append(out_r)

    risky_suppr.sort(key=lambda x: -int(x["citations_externes_total"]))
    print(f"\nSections A_SUPPRIMER avec citations externes : {len(risky_suppr)} / {total_suppr}")
    for x in risky_suppr[:10]:
        print(
            f"  {x['section_id']} | ext={x['citations_externes_total']:>3} (max {x['citations_externes_max']:>2}) "
            f"| int={x['citations_internes_total']:>2} | {x['vehicule_juridique']:<28s} | {x['title'][:55]}"
        )

    if output_csv is not None and enriched:
        output_csv.parent.mkdir(parents=True, exist_ok=True)
        with output_csv.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(enriched[0].keys()))
            w.writeheader()
            w.writerows(enriched)
        print(f"\nExport enrichi écrit dans : {output_csv}")

    db_updated = 0
    if update_db is not None:
        db_updated = apply_centrality_to_db(stats_by_section, db_path=update_db)
        print(f"Base SQLite mise à jour : {db_updated} sections enrichies ({update_db})")

    return {
        "total_sections": len(rows),
        "mapped_sections": len(stats_by_section),
        "risky_suppr_count": len(risky_suppr),
        "total_suppr_count": total_suppr,
        "top_risky_suppr": risky_suppr[:10],
        "db_updated": db_updated,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit de centralité juridique LEGI (mapping feuille, interne vs externe)."
    )
    parser.add_argument("--tar", type=Path, default=None, help="Archive Freemium_legi_global_*.tar.gz")
    parser.add_argument("--index", type=Path, default=None, help="Index JSON pré-calculé (relecture <1s)")
    parser.add_argument("--save-index", type=Path, default=None, help="Sauvegarder l'index global JSON pour réutilisation")
    parser.add_argument("--input", type=Path, default=Path("data/classifications_v2.csv"))
    parser.add_argument("--output", type=Path, default=None, help="Chemin CSV enrichi en sortie (optionnel)")
    parser.add_argument("--update-db", action="store_true", help="Inscrire les compteurs dans db/legi_milei_v2.sqlite")
    args = parser.parse_args(argv)

    run_audit(
        args.input,
        tar_path=args.tar,
        index_path=args.index,
        save_index=args.save_index,
        output_csv=args.output,
        update_db=DEFAULT_DB if args.update_db else None,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
