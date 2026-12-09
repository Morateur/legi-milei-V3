"""
Persistance SQLite v2 :
- runs : suivi de chaque exécution (provider, modèle, mode batch/realtime, budget max, coût réel)
- batches : suivi des jobs Batch API asynchrones (Claude / Gemini) pour soumettre & collecter plus tard
- sections : métadonnées extraites du LEGI + détection déterministe des coquilles vides (0 $)
- classifications : schéma v2 complet (catégorie, confiance, action, véhicule juridique, 3 sous-scores,
  drapeaux, articles clés, tokens cache read/write, coût USD exact, numéro de passe 1 ou 2)
"""
from __future__ import annotations
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from typing import Any

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL NOT NULL,
    ended_at REAL,
    label TEXT NOT NULL,
    provider TEXT NOT NULL,
    model_alias TEXT NOT NULL,
    model_id TEXT NOT NULL,
    mode TEXT NOT NULL,            -- 'batch' | 'realtime'
    pass_num INTEGER NOT NULL DEFAULT 1,
    grid_version TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    budget_cap_usd REAL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS batches (
    batch_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(run_id),
    external_batch_id TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL,
    model_id TEXT NOT NULL,
    display_name TEXT,
    status TEXT NOT NULL,          -- 'in_progress' | 'ended' | 'collected' | 'failed' | 'canceled'
    item_count INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
    actual_cost_usd REAL NOT NULL DEFAULT 0.0,
    submitted_at REAL NOT NULL,
    collected_at REAL,
    section_ids_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sections (
    section_id TEXT PRIMARY KEY,
    code_slug TEXT NOT NULL,
    code_id TEXT NOT NULL,
    code_titre TEXT NOT NULL,
    title TEXT NOT NULL,
    path TEXT NOT NULL,
    depth INTEGER NOT NULL,
    nb_articles INTEGER NOT NULL,
    nature_dominante TEXT NOT NULL DEFAULT 'INCONNUE',
    is_empty_shell INTEGER NOT NULL DEFAULT 0,
    payload_text TEXT NOT NULL,
    payload_truncated INTEGER NOT NULL DEFAULT 0,
    payload_chars INTEGER NOT NULL,
    payload_tokens_est INTEGER NOT NULL DEFAULT 0,
    payload_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sections_slug ON sections(code_slug);

CREATE TABLE IF NOT EXISTS classifications (
    cls_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(run_id),
    section_id TEXT NOT NULL REFERENCES sections(section_id),
    pass_num INTEGER NOT NULL DEFAULT 1,
    provider TEXT NOT NULL,
    model_used TEXT NOT NULL,
    categorie TEXT,
    confiance INTEGER,
    action_recommandee TEXT,
    vehicule_juridique TEXT,
    score_ordre_public INTEGER,
    score_bureaucratie INTEGER,
    score_substituabilite INTEGER,
    drapeaux_json TEXT,
    articles_cles_json TEXT,
    alternative TEXT,
    justification TEXT,
    raw_response TEXT,
    json_ok INTEGER NOT NULL,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    latency_s REAL NOT NULL DEFAULT 0.0,
    error TEXT,
    timestamp REAL NOT NULL,
    prompt_hash TEXT NOT NULL,
    UNIQUE(run_id, section_id)
);

CREATE INDEX IF NOT EXISTS idx_cls_run ON classifications(run_id);
CREATE INDEX IF NOT EXISTS idx_cls_section ON classifications(section_id);
CREATE INDEX IF NOT EXISTS idx_cls_cat ON classifications(categorie);
"""


def hash_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


@contextmanager
def connect(db_path: Path = DB_PATH):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(db_path: Path = DB_PATH) -> None:
    with connect(db_path) as c:
        c.executescript(SCHEMA)
        # Migration douce v3.1 / v3.2 / v3.5 : base_legislative_json + centralité LEGI + jurisprudence
        cols = {r["name"] for r in c.execute("PRAGMA table_info(sections)").fetchall()}
        if "base_legislative_json" not in cols:
            c.execute("ALTER TABLE sections ADD COLUMN base_legislative_json TEXT DEFAULT '[]'")
        for col in (
            "citations_externes_total",
            "citations_externes_max",
            "citations_internes_total",
            "juri_decisions_total",
            "juri_admin_count",
            "juri_judiciaire_count",
            "juri_constit_count",
        ):
            if col not in cols:
                c.execute(f"ALTER TABLE sections ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
        # Migration douce v3.5 : impact économique, public impacté et proposition concrète
        cls_cols = {r["name"] for r in c.execute("PRAGMA table_info(classifications)").fetchall()}
        if "score_impact_economique" not in cls_cols:
            c.execute("ALTER TABLE classifications ADD COLUMN score_impact_economique INTEGER")
        if "public_impacte" not in cls_cols:
            c.execute("ALTER TABLE classifications ADD COLUMN public_impacte TEXT")
        if "proposition_concrete" not in cls_cols:
            c.execute("ALTER TABLE classifications ADD COLUMN proposition_concrete TEXT")


def create_run(
    *,
    label: str,
    provider: str,
    model_alias: str,
    model_id: str,
    mode: str,
    pass_num: int,
    grid_version: str,
    prompt_version: str,
    budget_cap_usd: float | None = None,
    notes: str = "",
    db_path: Path = DB_PATH,
) -> int:
    init_db(db_path)
    with connect(db_path) as c:
        cur = c.execute(
            "INSERT INTO runs(started_at, label, provider, model_alias, model_id, mode, pass_num, "
            "grid_version, prompt_version, budget_cap_usd, notes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                time.time(),
                label,
                provider,
                model_alias,
                model_id,
                mode,
                pass_num,
                grid_version,
                prompt_version,
                budget_cap_usd,
                notes,
            ),
        )
        return int(cur.lastrowid)


def end_run(run_id: int, db_path: Path = DB_PATH) -> None:
    with connect(db_path) as c:
        c.execute("UPDATE runs SET ended_at=? WHERE run_id=?", (time.time(), run_id))


def register_batch(
    *,
    run_id: int,
    external_batch_id: str,
    provider: str,
    model_id: str,
    display_name: str,
    status: str,
    section_ids: list[str],
    estimated_cost_usd: float,
    db_path: Path = DB_PATH,
) -> int:
    init_db(db_path)
    with connect(db_path) as c:
        cur = c.execute(
            "INSERT INTO batches(run_id, external_batch_id, provider, model_id, display_name, status, "
            "item_count, estimated_cost_usd, submitted_at, section_ids_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                external_batch_id,
                provider,
                model_id,
                display_name,
                status,
                len(section_ids),
                estimated_cost_usd,
                time.time(),
                json.dumps(section_ids),
            ),
        )
        return int(cur.lastrowid)


def update_batch_status(
    external_batch_id: str,
    *,
    status: str,
    actual_cost_usd: float | None = None,
    collected: bool = False,
    db_path: Path = DB_PATH,
) -> None:
    with connect(db_path) as c:
        if collected:
            c.execute(
                "UPDATE batches SET status=?, actual_cost_usd=COALESCE(?, actual_cost_usd), collected_at=? "
                "WHERE external_batch_id=?",
                (status, actual_cost_usd, time.time(), external_batch_id),
            )
        else:
            c.execute(
                "UPDATE batches SET status=?, actual_cost_usd=COALESCE(?, actual_cost_usd) "
                "WHERE external_batch_id=?",
                (status, actual_cost_usd, external_batch_id),
            )


def list_batches(only_pending: bool = False, db_path: Path = DB_PATH) -> list[dict]:
    init_db(db_path)
    sql = "SELECT * FROM batches"
    if only_pending:
        sql += " WHERE status NOT IN ('collected', 'failed', 'canceled')"
    sql += " ORDER BY batch_pk DESC"
    with connect(db_path) as c:
        return [dict(r) for r in c.execute(sql).fetchall()]


def upsert_section(
    *,
    section_id: str,
    code_slug: str,
    code_id: str,
    code_titre: str,
    title: str,
    path: str,
    depth: int,
    nb_articles: int,
    nature_dominante: str,
    is_empty_shell: bool,
    payload_text: str,
    payload_truncated: bool,
    payload_tokens_est: int,
    base_legislative: list[str] | None = None,
    db_path: Path = DB_PATH,
) -> None:
    init_db(db_path)
    with connect(db_path) as c:
        c.execute(
            "INSERT OR REPLACE INTO sections(section_id, code_slug, code_id, code_titre, title, path, "
            "depth, nb_articles, nature_dominante, is_empty_shell, payload_text, payload_truncated, "
            "payload_chars, payload_tokens_est, payload_hash, base_legislative_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                section_id,
                code_slug,
                code_id,
                code_titre,
                title,
                path,
                depth,
                nb_articles,
                nature_dominante,
                int(is_empty_shell),
                payload_text,
                int(payload_truncated),
                len(payload_text),
                payload_tokens_est,
                hash_text(payload_text),
                json.dumps(base_legislative or [], ensure_ascii=False),
            ),
        )


def classified_section_ids(
    *,
    pass_num: int | None = None,
    code_slug: str | None = None,
    db_path: Path = DB_PATH,
) -> set[str]:
    """Retourne les section_id déjà classifiés avec succès (idempotence inter-runs)."""
    init_db(db_path)
    clauses = ["c.json_ok = 1"]
    params: list[Any] = []
    if pass_num is not None:
        clauses.append("c.pass_num = ?")
        params.append(pass_num)
    if code_slug is not None:
        clauses.append("s.code_slug = ?")
        params.append(code_slug)
    sql = (
        "SELECT DISTINCT c.section_id FROM classifications c "
        "JOIN sections s ON s.section_id = c.section_id "
        "WHERE " + " AND ".join(clauses)
    )
    with connect(db_path) as c:
        return {r["section_id"] for r in c.execute(sql, params).fetchall()}


def insert_classification(
    *,
    run_id: int,
    section_id: str,
    pass_num: int,
    provider: str,
    model_used: str,
    normalized: dict | None,
    raw_response: str,
    tokens_in: int,
    tokens_out: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
    cost_usd: float,
    latency_s: float,
    error: str | None,
    prompt_hash: str,
    db_path: Path = DB_PATH,
) -> None:
    p = normalized if isinstance(normalized, dict) else None
    scores = p.get("scores", {}) if p else {}
    json_ok = 1 if p is not None else 0
    with connect(db_path) as c:
        c.execute(
            "INSERT OR REPLACE INTO classifications("
            "run_id, section_id, pass_num, provider, model_used, categorie, confiance, "
            "action_recommandee, vehicule_juridique, score_ordre_public, score_bureaucratie, "
            "score_substituabilite, score_impact_economique, public_impacte, proposition_concrete, "
            "drapeaux_json, articles_cles_json, alternative, justification, "
            "raw_response, json_ok, tokens_in, tokens_out, cache_read_tokens, cache_write_tokens, "
            "cost_usd, latency_s, error, timestamp, prompt_hash) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                section_id,
                pass_num,
                provider,
                model_used,
                p.get("categorie") if p else None,
                p.get("confiance") if p else None,
                p.get("action_recommandee") if p else None,
                p.get("vehicule_juridique") if p else None,
                scores.get("necessite_ordre_public") if p else None,
                scores.get("fardeau_bureaucratique") if p else None,
                scores.get("substituabilite") if p else None,
                scores.get("impact_economique") if p else None,
                p.get("public_impacte") if p else None,
                p.get("proposition_concrete") if p else None,
                json.dumps(p.get("drapeaux", []), ensure_ascii=False) if p else None,
                json.dumps(p.get("articles_cles", []), ensure_ascii=False) if p else None,
                p.get("alternative") if p else None,
                p.get("justification") if p else None,
                raw_response,
                json_ok,
                tokens_in,
                tokens_out,
                cache_read_tokens,
                cache_write_tokens,
                cost_usd,
                latency_s,
                error,
                time.time(),
                prompt_hash,
            ),
        )


def total_spent_usd(db_path: Path = DB_PATH) -> float:
    init_db(db_path)
    with connect(db_path) as c:
        row = c.execute("SELECT COALESCE(SUM(cost_usd), 0.0) AS s FROM classifications").fetchone()
        return float(row["s"])


def effective_classifications(code_slug: str | None = None, db_path: Path = DB_PATH) -> list[dict]:
    """
    Retourne la meilleure classification valide par section :
    Passe 2 (modèle frontier) prioritaire sur Passe 1, puis dernier run_id en cas de ré-exécution.
    """
    init_db(db_path)
    where = "WHERE s.code_slug = ?" if code_slug else ""
    params = [code_slug] if code_slug else []
    sql = f"""
        WITH ranked AS (
            SELECT c.*, s.code_slug, s.code_titre, s.title, s.path, s.depth,
                   s.nb_articles, s.nature_dominante, s.payload_truncated,
                   COALESCE(s.base_legislative_json, '[]') AS base_legislative_json,
                   COALESCE(s.citations_externes_total, 0) AS citations_externes_total,
                   COALESCE(s.citations_externes_max, 0) AS citations_externes_max,
                   COALESCE(s.citations_internes_total, 0) AS citations_internes_total,
                   COALESCE(s.juri_decisions_total, 0) AS juri_decisions_total,
                   COALESCE(s.juri_admin_count, 0) AS juri_admin_count,
                   COALESCE(s.juri_judiciaire_count, 0) AS juri_judiciaire_count,
                   COALESCE(s.juri_constit_count, 0) AS juri_constit_count,
                   ROW_NUMBER() OVER (
                       PARTITION BY c.section_id
                       ORDER BY c.pass_num DESC, c.run_id DESC, c.cls_id DESC
                   ) AS rn
            FROM classifications c
            JOIN sections s ON s.section_id = c.section_id
            {where}
            AND c.json_ok = 1
        )
        SELECT * FROM ranked WHERE rn = 1
        ORDER BY code_slug, path, section_id
    """ if code_slug else """
        WITH ranked AS (
            SELECT c.*, s.code_slug, s.code_titre, s.title, s.path, s.depth,
                   s.nb_articles, s.nature_dominante, s.payload_truncated,
                   COALESCE(s.base_legislative_json, '[]') AS base_legislative_json,
                   COALESCE(s.citations_externes_total, 0) AS citations_externes_total,
                   COALESCE(s.citations_externes_max, 0) AS citations_externes_max,
                   COALESCE(s.citations_internes_total, 0) AS citations_internes_total,
                   COALESCE(s.juri_decisions_total, 0) AS juri_decisions_total,
                   COALESCE(s.juri_admin_count, 0) AS juri_admin_count,
                   COALESCE(s.juri_judiciaire_count, 0) AS juri_judiciaire_count,
                   COALESCE(s.juri_constit_count, 0) AS juri_constit_count,
                   ROW_NUMBER() OVER (
                       PARTITION BY c.section_id
                       ORDER BY c.pass_num DESC, c.run_id DESC, c.cls_id DESC
                   ) AS rn
            FROM classifications c
            JOIN sections s ON s.section_id = c.section_id
            WHERE c.json_ok = 1
        )
        SELECT * FROM ranked WHERE rn = 1
        ORDER BY code_slug, path, section_id
    """
    with connect(db_path) as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def global_stats(db_path: Path = DB_PATH) -> dict:
    init_db(db_path)
    rows = effective_classifications(db_path=db_path)
    with connect(db_path) as c:
        spent = float(c.execute("SELECT COALESCE(SUM(cost_usd), 0.0) FROM classifications").fetchone()[0])
        empties = int(c.execute("SELECT COUNT(*) FROM sections WHERE is_empty_shell = 1").fetchone()[0])
        runs_n = int(c.execute("SELECT COUNT(*) FROM runs").fetchone()[0])
    cats: dict[str, int] = {}
    vehicles: dict[str, int] = {}
    actions: dict[str, int] = {}
    pass2_n = 0
    for r in rows:
        cats[r["categorie"]] = cats.get(r["categorie"], 0) + 1
        vehicles[r["vehicule_juridique"]] = vehicles.get(r["vehicule_juridique"], 0) + 1
        actions[r["action_recommandee"]] = actions.get(r["action_recommandee"], 0) + 1
        if r["pass_num"] >= 2:
            pass2_n += 1
    return {
        "total_sections": len(rows),
        "pass2_sections": pass2_n,
        "empty_shells": empties,
        "runs": runs_n,
        "total_spent_usd": spent,
        "categories": cats,
        "vehicles": vehicles,
        "actions": actions,
    }
