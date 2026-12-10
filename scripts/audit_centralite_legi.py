#!/usr/bin/env python3
"""
Audit de centralité juridique (graphe de citations LEGI) sur `classifications_v2.csv`.

Contribution originale : Morateur (`Morateur/legi-milei-V3`, commit ef60049),
adaptée sans dépendance `pandas` avec option de mise en cache de l'index des citations
(`--save-index` / `--index`) et intégration directe dans la base SQLite (`--update-db`).

v2 (correctif de sens) : la version précédente lisait les liens `sens="cible"` et créditait
l'identifiant du lien. Or, dans le XML d'un article X, `<LIEN sens="cible" id="Y">` signifie
« Y cite X » : le compteur mesurait donc les renvois faits par Y (degré sortant).
Le calcul est désormais délégué à `centralite_legi.py` :
  - article citant : VIGUEUR ou ABROGE_DIFF, texte parent actif (/texte/version/) ;
  - liens `sens="source"` de type CITATION ou APPLICATION ;
  - un renvoi vers une ancienne version d'un article en vigueur est crédité à la version
    en vigueur (lignée <VERSIONS>) ; un article citant compte une fois par article cité ;
  - auto-citations ignorées ; mapping feuille (section la plus profonde du périmètre) :
      `citations_internes_total` : citations venant d'un autre article de la MÊME section ;
      `citations_externes_total` : citations venant d'une AUTRE section ou d'un AUTRE texte.
v3 : chaque citation rattachée par lignée reçoit un statut (exact, postérieure, même contenu,
non vérifiable, à risque). Une citation est « à risque » quand l'article qui cite est antérieur à la
version en vigueur ET que le texte de la version citée diffère fortement de celui de la version en
vigueur (numéro réécrit ou renuméroté). Par défaut, ces citations restent comptées et sont seulement
signalées ; `--exclure-a-risque` les retire du score. Voir `centralite_legi.py`.

L'index global sauvegardé (`--save-index`) porte une clé `_meta` (format, sens des liens, options).
Un index sans `_meta` date d'avant le correctif de sens : `load_centrality_index` le refuse.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys

try:  # import depuis le paquet (pipeline/publish.py)
    from scripts.centralite_legi import DEFAULT_LINK_TYPES, build_index
except ImportError:  # exécution directe : python scripts/audit_centralite_legi.py
    from centralite_legi import DEFAULT_LINK_TYPES, build_index

CITATION_TYPES = set(DEFAULT_LINK_TYPES)  # {"CITATION", "APPLICATION"}
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = PROJECT_ROOT / "db" / "legi_milei_v2.sqlite"

# Format de l'index global : 3 = correctif de sens (v2) + statuts de lignée (v3).
INDEX_FORMAT = 3
META_KEY = "_meta"


def load_centrality_index(path: Path, *, warn: bool = True) -> dict[str, dict[str, int]] | None:
    """
    Lit un index global de centralité et renvoie {section_id: compteurs}, sans la clé `_meta`.
    Renvoie None (avec un avertissement) si le fichier date d'avant le correctif de sens
    (pas de `_meta`, ou format < 2) : ses compteurs mesuraient les renvois SORTANTS.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    meta = data.get(META_KEY) if isinstance(data, dict) else None
    if not isinstance(meta, dict) or int(meta.get("format", 0)) < 2:
        if warn:
            print(
                f"[CENTRALITÉ] {path} ignoré : index antérieur au correctif de sens des liens "
                "(il compte les renvois sortants). Régénérez-le avec : "
                "python scripts/audit_centralite_legi.py --tar <archive> --save-index db/legi_centrality_index.json",
                file=sys.stderr,
                flush=True,
            )
        return None
    return {k: v for k, v in data.items() if k != META_KEY}


def compute_centrality(
    tar_path: Path,
    target_section_ids: set[str],
    *,
    save_global_index: Path | None = None,
    link_types: set[str] | None = None,
    exclude_risky: bool = False,
    compute_similarity: bool = True,
) -> tuple[dict[str, set[str]], Counter, Counter]:
    """
    Une passe streaming sur l'archive .tar.gz, puis résolution des citations.
    Retourne (section -> articles en vigueur mappés, citations internes, citations externes),
    les compteurs étant indexés par l'article CITÉ.
    """
    idx = build_index(
        Path(tar_path),
        target_section_ids,
        link_types or CITATION_TYPES,
        compute_similarity=compute_similarity,
        exclude_risky=exclude_risky,
    )

    section_to_articles: dict[str, set[str]] = defaultdict(set)
    for art_id in idx.active:
        leaf = idx.articles[art_id].leaf
        if leaf:
            section_to_articles[leaf].add(art_id)

    st = idx.stats
    print(f"Articles en vigueur (citants possibles) : {st['articles_actifs']:,}", flush=True)
    print(f"Articles mappés (feuille) : {sum(len(v) for v in section_to_articles.values()):,}", flush=True)
    print(
        f"Citations créditées : {st['citations_creditees']:,} "
        f"(dont {st['liens_resolus_par_lignee']:,} liens résolus par lignée ; "
        f"{st['liens_vers_lignee_morte']:,} vers une lignée morte, {st['liens_vers_id_absent']:,} vers un id absent ; "
        f"{st['citations_a_risque']:,} citations à risque "
        f"{'exclues du score' if exclude_risky else 'signalées et comptées'})",
        flush=True,
    )

    if save_global_index is not None:
        index_by_section: dict = {
            META_KEY: {
                "format": INDEX_FORMAT,
                "sens_liens": "source",
                "types_liens": sorted(link_types or CITATION_TYPES),
                "exclude_risky": bool(exclude_risky),
                "compute_similarity": bool(idx.compute_similarity),
                "archive": Path(tar_path).name,
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
        }
        index_by_section.update(idx.global_section_index())
        save_global_index.parent.mkdir(parents=True, exist_ok=True)
        save_global_index.write_text(
            json.dumps(index_by_section, separators=(",", ":")), encoding="utf-8"
        )
        print(
            f"Index global de centralité sauvegardé ({len(index_by_section) - 1:,} sections) -> {save_global_index}",
            flush=True,
        )

    return section_to_articles, Counter(idx.int_in), Counter(idx.ext_in)


DB_META_TABLE = "pipeline_meta"
DB_META_KEY = "centralite_format"


def centrality_db_is_current(db_path: Path = DEFAULT_DB) -> bool:
    """
    Vrai si les colonnes de centralité de la base ont été écrites par une version corrigée
    (marqueur `centralite_format` >= 2 dans la table `pipeline_meta`). Faux sinon : les valeurs
    présentes viennent alors de l'ancien calcul (renvois sortants) et ne doivent pas servir.
    """
    if not Path(db_path).exists():
        return False
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(f"SELECT value FROM {DB_META_TABLE} WHERE key=?", (DB_META_KEY,)).fetchone()
    except sqlite3.OperationalError:  # table absente : base jamais mise à jour par une version corrigée
        return False
    finally:
        conn.close()
    try:
        return row is not None and int(row[0]) >= 2
    except (TypeError, ValueError):
        return False


def apply_centrality_to_db(stats_by_section: dict[str, dict[str, int]], db_path: Path = DEFAULT_DB) -> int:
    if not db_path.exists():
        return 0
    stats_by_section = {k: v for k, v in stats_by_section.items() if k != META_KEY}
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
        conn.execute(f"CREATE TABLE IF NOT EXISTS {DB_META_TABLE} (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute(
            f"INSERT OR REPLACE INTO {DB_META_TABLE} (key, value) VALUES (?, ?)", (DB_META_KEY, str(INDEX_FORMAT))
        )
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
    exclude_risky: bool = False,
    compute_similarity: bool = True,
) -> dict:
    with classifications_csv.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    target_sections = {r["section_id"] for r in rows if r.get("section_id")}

    stats_by_section: dict[str, dict[str, int]] = {}
    if index_path is not None and index_path.exists():
        full_idx = load_centrality_index(index_path)
        if full_idx is None:
            raise ValueError(f"{index_path} date d'avant le correctif de sens : régénérez-le avec --tar.")
        for sid in target_sections:
            if sid in full_idx:
                stats_by_section[sid] = full_idx[sid]
    elif tar_path is not None:
        s_to_a, internal_in, external_in = compute_centrality(
            tar_path,
            target_sections,
            save_global_index=save_index,
            exclude_risky=exclude_risky,
            compute_similarity=compute_similarity,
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
    parser.add_argument(
        "--exclure-a-risque",
        action="store_true",
        help="Retirer du score les citations « à risque » (par défaut : signalées mais comptées)",
    )
    parser.add_argument(
        "--sans-similarite",
        action="store_true",
        help="Ne pas comparer les textes (plus rapide, moins de mémoire) : pas de statut « à risque »",
    )
    args = parser.parse_args(argv)

    run_audit(
        args.input,
        tar_path=args.tar,
        index_path=args.index,
        save_index=args.save_index,
        output_csv=args.output,
        update_db=DEFAULT_DB if args.update_db else None,
        exclude_risky=args.exclure_a_risque,
        compute_similarity=not args.sans_similarite,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
