"""
Orchestrateur v2 :
- Mode temps réel (calibration / tests ciblés avec plafond budgétaire strict)
- Mode Batch API (-50% + Prompt Caching, soumission asynchrone + collecte ultérieure)
- Mode Escalade Passe 2 (sélectionne les sections stratégiques/ambiguës de la Passe 1
  et les soumet au modèle frontier dans la limite du budget USD restant)
"""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
from pathlib import Path
import re
import threading
from typing import Callable

from . import codes as _codes
from . import db
from .config import (
    DB_PATH,
    GRID_VERSION,
    PROJECT_ROOT,
    PROMPT_VERSION,
    V1_BASELINE_DIR,
    ModelSpec,
    resolve_model,
)
from .extractor import (
    build_section_payload,
    detect_dominant_nature,
    detect_statutory_dependency,
    estimate_tokens,
    is_overseas_section,
    load_section,
    merge_small_sibling_sections,
)
from .prompting import SYSTEM_PROMPT_V2, build_user_prompt, validate_classification
from .providers import BatchItem, make_provider

# Taille maximale d'un lot envoyé dans un seul appel Batch API
MAX_BATCH_CHUNK = 5_000

_OBSOLETE_CLAIM_RE = re.compile(
    r"obsol|d[eé]suet|lettre morte|inappliqu|jamais appliqu|caduc|anachroni",
    re.IGNORECASE,
)


def _load_empirical_signals(db_path: Path = DB_PATH) -> tuple[dict[str, dict[str, int | None]], bool, bool]:
    """
    Charge les compteurs empiriques pré-calculés (centralité LEGI + jurisprudence Open Data + Judilibre)
    pour injection automatique dans les prompts V3.2 dès la Passe 1 (coût 0 $).
    Renvoie (signaux, au moins une source disponible, centralité connue). Si l'index de centralité
    manque ou date d'avant le correctif de sens, les champs de centralité valent None.
    """
    signals: dict[str, dict[str, int | None]] = {}
    cent_known = False
    cent_path = PROJECT_ROOT / "db" / "legi_centrality_index.json"
    arts_path = PROJECT_ROOT / "db" / "legi_articles_index.json"
    juri_path = PROJECT_ROOT / "db" / "jurisprudence_index.json"
    judi_path = PROJECT_ROOT / "db" / "judilibre_sections_cache.json"

    has_any = False
    if cent_path.exists():
        # Un index antérieur au correctif de sens des liens (renvois sortants) est ignoré :
        # mieux vaut aucune donnée de centralité dans le prompt qu'une donnée inversée.
        from scripts.audit_centralite_legi import load_centrality_index

        cent_idx = load_centrality_index(cent_path)
        if cent_idx is not None:
            has_any = True
            cent_known = True
            for sid, st in cent_idx.items():
                signals[sid] = {
                    "citations_externes_total": int(st.get("citations_externes_total", 0)),
                    "citations_externes_max": int(st.get("citations_externes_max", 0)),
                    "juri_decisions_total": 0,
                    "juri_admin_count": 0,
                    "juri_judiciaire_count": 0,
                    "juri_constit_count": 0,
                }

    if arts_path.exists() and juri_path.exists():
        has_any = True
        from scripts import audit_jurisprudence

        arts_idx = json.loads(arts_path.read_text(encoding="utf-8"))
        juri_idx = json.loads(juri_path.read_text(encoding="utf-8"))
        known_sids: set[str] | None = None
        if db_path.exists():
            with db.connect(db_path) as c:
                known_sids = {r["section_id"] for r in c.execute("SELECT section_id FROM sections").fetchall()}
        jstats = audit_jurisprudence.aggregate_to_sections(arts_idx, juri_idx, known_section_ids=known_sids)
        for sid, jst in jstats.items():
            entry = signals.setdefault(
                sid,
                {
                    "citations_externes_total": 0 if cent_known else None,
                    "citations_externes_max": 0 if cent_known else None,
                    "juri_decisions_total": 0,
                    "juri_admin_count": 0,
                    "juri_judiciaire_count": 0,
                    "juri_constit_count": 0,
                },
            )
            entry.update(jst)

    if judi_path.exists():
        has_any = True
        judi_secs = json.loads(judi_path.read_text(encoding="utf-8")).get("sections", {})
        for sid, jentry in judi_secs.items():
            jtot = int(jentry.get("total") or 0)
            entry = signals.setdefault(
                sid,
                {
                    "citations_externes_total": 0 if cent_known else None,
                    "citations_externes_max": 0 if cent_known else None,
                    "juri_decisions_total": 0,
                    "juri_admin_count": 0,
                    "juri_judiciaire_count": 0,
                    "juri_constit_count": 0,
                },
            )
            entry["juri_judiciaire_count"] = max(entry["juri_judiciaire_count"], jtot)
            entry["juri_decisions_total"] = (
                entry["juri_admin_count"] + entry["juri_judiciaire_count"] + entry["juri_constit_count"]
            )

    return signals, has_any, cent_known


def _opt_int(v) -> int | None:
    """int(v), sauf None (centralité inconnue) conservé tel quel."""
    return None if v is None else int(v)


def _load_v4_article_signals() -> tuple[dict[str, list[str]], dict[str, int]]:
    """
    Charge les signaux V4 gratuits par `art_id` LEGIARTI :
      - alertes objectives du compilateur (`data/linter_faults.csv`)
      - scores de flou rédactionnel (`db/legi_axioms_report.json`)
    pour injection dans le prompt V3.5 dès la Passe 1 (coût 0 $).
    """
    alerts_by_art: dict[str, list[str]] = {}
    amb_by_art: dict[str, int] = {}

    faults_csv = PROJECT_ROOT / "data" / "linter_faults.csv"
    if faults_csv.exists():
        try:
            with faults_csv.open(encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    aid = (r.get("src_id") or "").strip()
                    if not aid:
                        continue
                    lbl = f"{r.get('kind', '')}: {(r.get('title') or '')[:90]}"
                    alerts_by_art.setdefault(aid, []).append(lbl)
        except Exception:
            pass

    axioms_json = PROJECT_ROOT / "db" / "legi_axioms_report.json"
    if axioms_json.exists():
        try:
            ax = json.loads(axioms_json.read_text(encoding="utf-8"))
            axe1 = ax.get("axe1") or {}
            for bucket in ("litigation_factories", "interpretation_bombs"):
                for item in axe1.get(bucket, []):
                    aid = item.get("art_id") or ""
                    sc = int(item.get("score") or 0)
                    if aid and sc > amb_by_art.get(aid, 0):
                        amb_by_art[aid] = sc
        except Exception:
            pass

    return alerts_by_art, amb_by_art


def prepare_items_for_slugs(
    slugs: list[str],
    *,
    pass_num: int = 1,
    skip_already_done: bool = True,
    limit: int | None = None,
    skip_overseas: bool = False,
    overseas_counters_only: bool = False,
    merge_small_sections: bool = False,
    extracted_root: Path | None = None,
    db_path: Path = DB_PATH,
) -> tuple[list[tuple[BatchItem, int, str]], int]:
    """
    Extrait les articles LEGI, persiste les sections en base, détecte les coquilles mortes (0 $),
    applique optionnellement les leviers locaux (`skip_overseas`, `merge_small_sections`),
    et retourne [(BatchItem, est_input_tokens, prompt_hash), ...], nb_empty_shells.
    """
    db.init_db(db_path)
    done_ids = db.classified_section_ids(pass_num=pass_num, db_path=db_path) if skip_already_done else set()
    empirical_map, empirical_available, centrality_known = (
        _load_empirical_signals(db_path=db_path) if extracted_root is None else ({}, False, False)
    )
    cent_default = 0 if centrality_known else None
    v4_alerts_by_art, v4_amb_by_art = _load_v4_article_signals() if extracted_root is None else ({}, {})
    items: list[tuple[BatchItem, int, str]] = []
    empty_shells = 0
    raw_entries: list[dict] = []

    for slug in slugs:
        cfg = _codes.CODES[slug]
        leaves = _codes.load_leaf_rows(slug)
        for row in leaves:
            sid = row["id"]
            if sid in done_ids:
                continue

            if skip_overseas and is_overseas_section(row["title"], row["path"], counters_only=overseas_counters_only):
                continue

            sec = load_section(sid, cfg["legitext_id"], extracted_root=extracted_root)
            if sec is None or not sec.articles:
                empty_shells += 1
                db.upsert_section(
                    section_id=sid,
                    code_slug=slug,
                    code_id=cfg["legitext_id"],
                    code_titre=cfg["titre"],
                    title=row["title"],
                    path=row["path"],
                    depth=row["depth"],
                    nb_articles=0,
                    nature_dominante="ABROGEE_VIDE",
                    is_empty_shell=True,
                    payload_text="",
                    payload_truncated=False,
                    payload_tokens_est=0,
                    db_path=db_path,
                )
                continue

            payload, truncated = build_section_payload(sec)
            if skip_overseas and is_overseas_section(row["title"], row["path"], payload, counters_only=overseas_counters_only):
                continue

            nature = detect_dominant_nature(sec.articles, row["path"])
            dep = detect_statutory_dependency(
                code_legitext_id=cfg["legitext_id"],
                title=row["title"],
                path=row["path"],
                payload_text=payload,
                article_nums=[a.num for a in sec.articles],
                nature_dominante=nature,
                extracted_root=extracted_root,
            )
            emp = empirical_map.get(sid, {})
            sec_alerts: list[str] = []
            sec_amb_max = 0
            for a in sec.articles:
                aid = getattr(a, "id", "") or getattr(a, "art_id", "")
                if aid in v4_alerts_by_art:
                    sec_alerts.extend(v4_alerts_by_art[aid])
                if aid in v4_amb_by_art and v4_amb_by_art[aid] > sec_amb_max:
                    sec_amb_max = v4_amb_by_art[aid]

            raw_entries.append({
                "section_id": sid,
                "code_slug": slug,
                "code_id": cfg["legitext_id"],
                "code_titre": cfg["titre"],
                "title": row["title"],
                "path": row["path"],
                "depth": row["depth"],
                "nb_articles": len(sec.articles),
                "nature_dominante": nature,
                "payload": payload,
                "truncated": truncated,
                "articles": sec.articles,
                "base_l_list": dep["linked_l_articles"] or dep["linked_l_chapters"],
                "base_legislative_summary": dep["summary"],
                "citations_externes_total": _opt_int(emp.get("citations_externes_total", cent_default)),
                "citations_externes_max": _opt_int(emp.get("citations_externes_max", cent_default)),
                "juri_decisions_total": int(emp.get("juri_decisions_total", 0)),
                "juri_admin_count": int(emp.get("juri_admin_count", 0)),
                "juri_judiciaire_count": int(emp.get("juri_judiciaire_count", 0)),
                "juri_constit_count": int(emp.get("juri_constit_count", 0)),
                "linter_alerts": sec_alerts[:5],
                "ambiguity_score_max": sec_amb_max,
            })
            if not merge_small_sections and limit is not None and len(raw_entries) >= limit:
                break
        if not merge_small_sections and limit is not None and len(raw_entries) >= limit:
            break

    final_entries = merge_small_sibling_sections(raw_entries) if merge_small_sections else raw_entries
    if limit is not None:
        final_entries = final_entries[:limit]

    for e in final_entries:
        sid = e["section_id"]
        user_prompt = build_user_prompt(
            code_titre=e["code_titre"],
            breadcrumb=e["path"],
            section_id=sid,
            nb_articles=e["nb_articles"],
            nature_dominante=e["nature_dominante"],
            payload=e["payload"],
            truncated=e["truncated"],
            base_legislative=e["base_legislative_summary"],
            citations_externes_total=e["citations_externes_total"],
            citations_externes_max=e["citations_externes_max"],
            juri_decisions_total=e["juri_decisions_total"],
            juri_admin_count=e["juri_admin_count"],
            juri_judiciaire_count=e["juri_judiciaire_count"],
            juri_constit_count=e["juri_constit_count"],
            empirical_known=empirical_available,
            linter_alerts=e["linter_alerts"] or None,
            ambiguity_score_max=e["ambiguity_score_max"],
        )
        est_in_tok = estimate_tokens(user_prompt)

        db.upsert_section(
            section_id=sid,
            code_slug=e["code_slug"],
            code_id=e["code_id"],
            code_titre=e["code_titre"],
            title=e["title"],
            path=e["path"],
            depth=e["depth"],
            nb_articles=e["nb_articles"],
            nature_dominante=e["nature_dominante"],
            is_empty_shell=False,
            payload_text=e["payload"],
            payload_truncated=e["truncated"],
            payload_tokens_est=est_in_tok,
            base_legislative=e["base_l_list"],
            db_path=db_path,
        )

        p_hash = db.hash_text(SYSTEM_PROMPT_V2 + "\n---\n" + user_prompt)
        items.append(
            (
                BatchItem(custom_id=sid, system_prompt=SYSTEM_PROMPT_V2, user_prompt=user_prompt),
                est_in_tok,
                p_hash,
            )
        )

    return items, empty_shells


def _estimate_item_cost(spec: ModelSpec, est_user_tokens: int, *, is_batch: bool, est_out_tokens: int | None = None) -> float:
    if est_out_tokens is None:
        # Mistral Large 4 est un modèle de raisonnement (~2800-3000 tokens thinking + JSON en effort=low)
        est_out_tokens = 2900 if "large-4" in spec.model_id else 380
    # Inclut l'overhead du schéma JSON compilé dans le préfixe mis en cache (~800 tokens)
    sys_tok = estimate_tokens(SYSTEM_PROMPT_V2) + 800
    return spec.compute_cost(
        tokens_in=est_user_tokens + int(sys_tok * 0.10),
        tokens_out=est_out_tokens,
        cache_read_tokens=int(sys_tok * 0.90),
        cache_write_tokens=0,
        is_batch=is_batch,
    )


def apply_budget_cap(
    prepared: list[tuple[BatchItem, int, str]],
    spec: ModelSpec,
    max_budget_usd: float | None,
    *,
    is_batch: bool,
) -> tuple[list[tuple[BatchItem, int, str]], float]:
    """Tronque proprement la liste d'items pour ne jamais dépasser max_budget_usd."""
    if max_budget_usd is None:
        total = sum(_estimate_item_cost(spec, tok, is_batch=is_batch) for _, tok, _ in prepared)
        return prepared, total

    selected: list[tuple[BatchItem, int, str]] = []
    acc = 0.0
    for entry in prepared:
        c = _estimate_item_cost(spec, entry[1], is_batch=is_batch)
        if acc + c > max_budget_usd and selected:
            break
        if acc + c > max_budget_usd and not selected:
            break
        selected.append(entry)
        acc += c
    return selected, acc


def run_realtime(
    slugs: list[str],
    *,
    model_name: str,
    max_budget_usd: float | None = None,
    limit: int | None = None,
    pass_num: int = 1,
    workers: int = 1,
    extracted_root: Path | None = None,
    db_path: Path = DB_PATH,
    on_progress: Callable[[int, int, str, bool, float, str], None] | None = None,
) -> dict:
    """Exécution synchrone ou parallèle (--workers N) avec plafond budgétaire strict et reprise SQLite."""
    spec = resolve_model(model_name)
    provider = make_provider(spec)
    prepared, empties = prepare_items_for_slugs(
        slugs,
        pass_num=pass_num,
        skip_already_done=True,
        limit=limit,
        extracted_root=extracted_root,
        db_path=db_path,
    )
    if not prepared:
        return {"run_id": None, "processed": 0, "ok": 0, "spent_usd": 0.0, "empty_shells": empties}

    run_id = db.create_run(
        label=f"rt_p{pass_num}_{spec.alias}_{len(slugs)}codes",
        provider=spec.provider,
        model_alias=spec.alias,
        model_id=spec.model_id,
        mode="realtime",
        pass_num=pass_num,
        grid_version=GRID_VERSION,
        prompt_version=PROMPT_VERSION,
        budget_cap_usd=max_budget_usd,
        notes=f"slugs={','.join(slugs[:10])} (workers={workers})",
        db_path=db_path,
    )

    spent = 0.0
    ok_count = 0
    processed = 0
    stopped_budget = False
    lock = threading.Lock()
    stop_event = threading.Event()

    def _record(item: BatchItem, p_hash: str, resp) -> None:
        nonlocal spent, ok_count, processed, stopped_budget
        valid, norm, verr = validate_classification(resp.parsed) if resp.ok else (False, None, resp.error)
        with lock:
            spent += resp.cost_usd
            processed += 1
            if valid:
                ok_count += 1
            if max_budget_usd is not None and spent >= max_budget_usd:
                stopped_budget = True
                stop_event.set()
            db.insert_classification(
                run_id=run_id,
                section_id=item.custom_id,
                pass_num=pass_num,
                provider=spec.provider,
                model_used=resp.model_used,
                normalized=norm,
                raw_response=resp.raw_content,
                tokens_in=resp.tokens_in,
                tokens_out=resp.tokens_out,
                cache_read_tokens=resp.cache_read_tokens,
                cache_write_tokens=resp.cache_write_tokens,
                cost_usd=resp.cost_usd,
                latency_s=resp.latency_s,
                error=None if valid else (verr or resp.error),
                prompt_hash=p_hash,
                db_path=db_path,
            )
            cur_idx = processed
            cur_spent = spent
        if on_progress:
            summary_msg = f"{norm['categorie']} ({norm['confiance']}%, {norm['vehicule_juridique']})" if norm else f"ERR: {verr}"
            on_progress(cur_idx, len(prepared), item.custom_id, valid, cur_spent, summary_msg)

    if workers <= 1:
        for item, est_tok, p_hash in prepared:
            if max_budget_usd is not None:
                next_est = _estimate_item_cost(spec, est_tok, is_batch=False)
                if spent + next_est > max_budget_usd:
                    stopped_budget = True
                    break
            resp = provider.call_realtime(item)
            _record(item, p_hash, resp)
            if stop_event.is_set():
                break
    else:
        def _worker(entry):
            item, _est_tok, p_hash = entry
            if stop_event.is_set():
                return
            resp = provider.call_realtime(item)
            # Arrêt propre en cas de 402 (crédit épuisé) pour éviter des appels inutiles
            if not resp.ok and resp.error and "HTTP 402" in resp.error:
                stop_event.set()
            _record(item, p_hash, resp)

        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = [ex.submit(_worker, e) for e in prepared]
            for fut in as_completed(futures):
                fut.result()

    db.end_run(run_id, db_path=db_path)
    return {
        "run_id": run_id,
        "processed": processed,
        "ok": ok_count,
        "spent_usd": spent,
        "empty_shells": empties,
        "stopped_by_budget": stopped_budget,
    }


def submit_batch_for_slugs(
    slugs: list[str],
    *,
    model_name: str,
    max_budget_usd: float | None = None,
    limit: int | None = None,
    pass_num: int = 1,
    skip_overseas: bool = False,
    overseas_counters_only: bool = False,
    merge_small_sections: bool = False,
    dry_run: bool = False,
    extracted_root: Path | None = None,
    db_path: Path = DB_PATH,
) -> dict:
    """Prépare et soumet un ou plusieurs lots Batch API (-50% + Cache) sous plafond budgétaire."""
    spec = resolve_model(model_name)
    prepared, empties = prepare_items_for_slugs(
        slugs,
        pass_num=pass_num,
        skip_already_done=True,
        limit=limit,
        skip_overseas=skip_overseas,
        overseas_counters_only=overseas_counters_only,
        merge_small_sections=merge_small_sections,
        extracted_root=extracted_root,
        db_path=db_path,
    )
    selected, est_cost = apply_budget_cap(prepared, spec, max_budget_usd, is_batch=True)

    if dry_run or not selected:
        return {
            "dry_run": dry_run,
            "model": spec.display_name,
            "candidate_sections": len(prepared),
            "selected_sections": len(selected),
            "skipped_by_budget": len(prepared) - len(selected),
            "empty_shells": empties,
            "estimated_cost_usd": est_cost,
            "batches": [],
        }

    provider = make_provider(spec)
    run_id = db.create_run(
        label=f"batch_p{pass_num}_{spec.alias}_{len(slugs)}codes",
        provider=spec.provider,
        model_alias=spec.alias,
        model_id=spec.model_id,
        mode="batch",
        pass_num=pass_num,
        grid_version=GRID_VERSION,
        prompt_version=PROMPT_VERSION,
        budget_cap_usd=max_budget_usd,
        notes=f"slugs={','.join(slugs[:10])} (selected={len(selected)}/{len(prepared)})",
        db_path=db_path,
    )

    submitted_batches = []
    for chunk_idx in range(0, len(selected), MAX_BATCH_CHUNK):
        chunk = selected[chunk_idx : chunk_idx + MAX_BATCH_CHUNK]
        batch_items = [c[0] for c in chunk]
        chunk_est = sum(_estimate_item_cost(spec, c[1], is_batch=True) for c in chunk)
        display = f"legi_milei_v2_run{run_id}_part{chunk_idx // MAX_BATCH_CHUNK + 1}"
        info = provider.submit_batch(batch_items, display_name=display)
        db.register_batch(
            run_id=run_id,
            external_batch_id=info.external_batch_id,
            provider=spec.provider,
            model_id=spec.model_id,
            display_name=display,
            status=info.status,
            section_ids=[it.custom_id for it in batch_items],
            estimated_cost_usd=chunk_est,
            db_path=db_path,
        )
        submitted_batches.append({
            "external_batch_id": info.external_batch_id,
            "items": len(batch_items),
            "estimated_cost_usd": chunk_est,
            "status": info.status,
        })

    return {
        "dry_run": False,
        "run_id": run_id,
        "model": spec.display_name,
        "candidate_sections": len(prepared),
        "selected_sections": len(selected),
        "skipped_by_budget": len(prepared) - len(selected),
        "empty_shells": empties,
        "estimated_cost_usd": est_cost,
        "batches": submitted_batches,
    }


def collect_batches(
    *,
    external_batch_id: str | None = None,
    db_path: Path = DB_PATH,
) -> list[dict]:
    """Interroge les batches en attente et ingère dans SQLite ceux qui sont terminés."""
    batches = db.list_batches(only_pending=(external_batch_id is None), db_path=db_path)
    if external_batch_id:
        batches = [b for b in batches if b["external_batch_id"] == external_batch_id]

    reports = []
    for b in batches:
        spec = resolve_model(b["model_id"])
        provider = make_provider(spec)
        info = provider.get_batch_status(b["external_batch_id"])
        if info.status != "ended":
            db.update_batch_status(b["external_batch_id"], status=info.status, db_path=db_path)
            reports.append({
                "external_batch_id": b["external_batch_id"],
                "status": info.status,
                "succeeded": info.succeeded,
                "total": info.total,
                "ingested": 0,
                "cost_usd": 0.0,
            })
            continue

        # Récupère le pass_num du run parent + base législative des sections pour garde-fou anti-décret captif
        with db.connect(db_path) as c:
            run_row = c.execute("SELECT pass_num FROM runs WHERE run_id=?", (b["run_id"],)).fetchone()
            pass_num = int(run_row["pass_num"]) if run_row else 1
            base_l_map = {
                r["section_id"]: bool(json.loads(r["base_legislative_json"] or "[]"))
                for r in c.execute("SELECT section_id, base_legislative_json FROM sections").fetchall()
            }

        results = provider.collect_batch_results(b["external_batch_id"])
        ingested_ok = 0
        total_cost = 0.0
        for resp in results:
            has_bl = base_l_map.get(resp.custom_id, False)
            valid, norm, verr = validate_classification(resp.parsed, has_base_legislative=has_bl) if resp.ok else (False, None, resp.error)
            total_cost += resp.cost_usd
            if valid:
                ingested_ok += 1
            db.insert_classification(
                run_id=b["run_id"],
                section_id=resp.custom_id,
                pass_num=pass_num,
                provider=spec.provider,
                model_used=resp.model_used,
                normalized=norm,
                raw_response=resp.raw_content,
                tokens_in=resp.tokens_in,
                tokens_out=resp.tokens_out,
                cache_read_tokens=resp.cache_read_tokens,
                cache_write_tokens=resp.cache_write_tokens,
                cost_usd=resp.cost_usd,
                latency_s=0.0,
                error=None if valid else (verr or resp.error),
                prompt_hash=f"batch:{b['external_batch_id']}",
                db_path=db_path,
            )

        db.update_batch_status(
            b["external_batch_id"],
            status="collected",
            actual_cost_usd=total_cost,
            collected=True,
            db_path=db_path,
        )
        db.end_run(b["run_id"], db_path=db_path)
        reports.append({
            "external_batch_id": b["external_batch_id"],
            "status": "collected",
            "succeeded": ingested_ok,
            "total": len(results),
            "ingested": ingested_ok,
            "cost_usd": total_cost,
        })
    return reports


def _load_v1_categories_map() -> dict[str, str]:
    p = V1_BASELINE_DIR / "classifications.csv"
    if not p.exists():
        return {}
    out: dict[str, str] = {}
    with p.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            out[r["section_id"]] = r["categorie"]
    return out


def select_pass2_candidates(
    *,
    confidence_threshold: int = 78,
    priority_slugs: set[str] | None = None,
    include_v1_disagreements: bool = True,
    db_path: Path = DB_PATH,
) -> list[dict]:
    """
    Sélectionne et classe par priorité les sections de Passe 1 à escalader vers Passe 2
    (modèle frontier : Sonnet / Opus / Gemini Pro) :
      1. Sections classées INDISPENSABLE en Passe 1 (vérification des ancres du droit)
      2. Confiance Passe 1 < confidence_threshold (cas frontières / ambigus)
      3. Drapeaux sensibles (CONST, REGALIEN, SURTRANSPOSITION_UE)
      4. Désaccord de catégorie entre Passe 1 et la v1 Mistral Small 4
      5. Sections appartenant aux codes prioritaires demandés
    """
    db.init_db(db_path)
    already_p2 = db.classified_section_ids(pass_num=2, db_path=db_path)
    v1_map = _load_v1_categories_map() if include_v1_disagreements else {}

    with db.connect(db_path) as c:
        rows = c.execute(
            """
            SELECT c.section_id, c.categorie, c.confiance, c.drapeaux_json,
                   s.code_slug, s.code_titre, s.title, s.path, s.nb_articles,
                   s.nature_dominante, s.payload_text, s.payload_truncated, s.payload_tokens_est
            FROM classifications c
            JOIN sections s ON s.section_id = c.section_id
            WHERE c.pass_num = 1 AND c.json_ok = 1
            """
        ).fetchall()

    scored: list[tuple[int, dict]] = []
    seen: set[str] = set()
    for r in rows:
        sid = r["section_id"]
        if sid in already_p2 or sid in seen:
            continue
        seen.add(sid)

        flags = set(json.loads(r["drapeaux_json"] or "[]"))
        score = 0
        reasons: list[str] = []

        if r["categorie"] == "INDISPENSABLE":
            score += 40
            reasons.append("ancre_INDISPENSABLE")
        if (r["confiance"] or 0) < confidence_threshold:
            score += 35 + max(0, confidence_threshold - (r["confiance"] or 0)) // 2
            reasons.append(f"conf_basse({r['confiance']})")
        if flags & {"CONST", "REGALIEN", "SURTRANSPOSITION_UE"}:
            score += 20
            reasons.append("drapeau_sensible")
        if include_v1_disagreements and sid in v1_map and v1_map[sid] != r["categorie"]:
            score += 25
            reasons.append(f"desaccord_v1({v1_map[sid]}->{r['categorie']})")
        if priority_slugs and r["code_slug"] in priority_slugs:
            score += 15
            reasons.append("code_prioritaire")

        if score > 0:
            item = dict(r)
            item["escalation_score"] = score
            item["escalation_reasons"] = reasons
            scored.append((score, item))

    scored.sort(key=lambda x: (-x[0], -x[1]["nb_articles"]))
    return [x[1] for x in scored]


def submit_pass2_escalation(
    *,
    model_name: str = "claude-sonnet",
    max_budget_usd: float = 24.0,
    confidence_threshold: int = 78,
    priority_slugs: list[str] | None = None,
    dry_run: bool = False,
    db_path: Path = DB_PATH,
) -> dict:
    """Soumet un Batch API Passe 2 sur les candidats les plus prioritaires dans le budget donné."""
    spec = resolve_model(model_name)
    candidates = select_pass2_candidates(
        confidence_threshold=confidence_threshold,
        priority_slugs=set(priority_slugs) if priority_slugs else None,
        db_path=db_path,
    )
    prepared: list[tuple[BatchItem, int, str]] = []
    for row in candidates:
        user_prompt = build_user_prompt(
            code_titre=row["code_titre"],
            breadcrumb=row["path"],
            section_id=row["section_id"],
            nb_articles=row["nb_articles"],
            nature_dominante=row["nature_dominante"],
            payload=row["payload_text"],
            truncated=bool(row["payload_truncated"]),
        )
        tok = row["payload_tokens_est"] or estimate_tokens(user_prompt)
        p_hash = db.hash_text(SYSTEM_PROMPT_V2 + "\n---\n" + user_prompt)
        prepared.append(
            (BatchItem(custom_id=row["section_id"], system_prompt=SYSTEM_PROMPT_V2, user_prompt=user_prompt), tok, p_hash)
        )

    selected, est_cost = apply_budget_cap(prepared, spec, max_budget_usd, is_batch=True)
    if dry_run or not selected:
        return {
            "dry_run": dry_run,
            "model": spec.display_name,
            "total_candidates": len(candidates),
            "selected_sections": len(selected),
            "estimated_cost_usd": est_cost,
            "batches": [],
        }

    provider = make_provider(spec)
    run_id = db.create_run(
        label=f"batch_p2_escalate_{spec.alias}",
        provider=spec.provider,
        model_alias=spec.alias,
        model_id=spec.model_id,
        mode="batch",
        pass_num=2,
        grid_version=GRID_VERSION,
        prompt_version=PROMPT_VERSION,
        budget_cap_usd=max_budget_usd,
        notes=f"Escalade Passe 2 : {len(selected)}/{len(candidates)} candidats",
        db_path=db_path,
    )

    submitted = []
    for chunk_idx in range(0, len(selected), MAX_BATCH_CHUNK):
        chunk = selected[chunk_idx : chunk_idx + MAX_BATCH_CHUNK]
        batch_items = [c[0] for c in chunk]
        chunk_est = sum(_estimate_item_cost(spec, c[1], is_batch=True) for c in chunk)
        display = f"legi_milei_v2_pass2_run{run_id}_part{chunk_idx // MAX_BATCH_CHUNK + 1}"
        if spec.provider == "claude":
            info = provider.submit_batch(batch_items, display_name=display, effort="medium")
        else:
            info = provider.submit_batch(batch_items, display_name=display)
        db.register_batch(
            run_id=run_id,
            external_batch_id=info.external_batch_id,
            provider=spec.provider,
            model_id=spec.model_id,
            display_name=display,
            status=info.status,
            section_ids=[it.custom_id for it in batch_items],
            estimated_cost_usd=chunk_est,
            db_path=db_path,
        )
        submitted.append({
            "external_batch_id": info.external_batch_id,
            "items": len(batch_items),
            "estimated_cost_usd": chunk_est,
            "status": info.status,
        })

    return {
        "dry_run": False,
        "run_id": run_id,
        "model": spec.display_name,
        "total_candidates": len(candidates),
        "selected_sections": len(selected),
        "estimated_cost_usd": est_cost,
        "batches": submitted,
    }


def select_jurisprudence_pass2_candidates(
    *,
    min_decisions_high: int = 50,
    min_decisions_obsolete_claim: int = 20,
    include_constit_a_supprimer: bool = True,
    code_slugs: set[str] | None = None,
    db_path: Path = DB_PATH,
) -> list[dict]:
    """
    Sélectionne les sections en tension entre verdict Passe 1 (`A_SUPPRIMER`) et réalité jurisprudentielle :
      - Priorité 1 (+1000) : l'IA a invoqué obsolescence / désuétude / caducité alors que >= 20 décisions existent
      - Priorité 2 (+500)  : section A_SUPPRIMER avec fort volume contentieux (>= 50 décisions)
      - Priorité 3 (+200)  : section A_SUPPRIMER ayant fait l'objet d'une décision Conseil constitutionnel / QPC
    Ignore les sections déjà relues en Passe 2 (idempotent).
    """
    db.init_db(db_path)
    already_p2 = db.classified_section_ids(pass_num=2, db_path=db_path)
    eff = db.effective_classifications(db_path=db_path)

    with db.connect(db_path) as c:
        payloads = {
            r["section_id"]: r["payload_text"]
            for r in c.execute("SELECT section_id, payload_text FROM sections").fetchall()
        }

    scored: list[tuple[int, int, dict]] = []
    for r in eff:
        sid = r["section_id"]
        if sid in already_p2 or r["categorie"] != "A_SUPPRIMER":
            continue
        if code_slugs and r["code_slug"] not in code_slugs:
            continue

        jtot = int(r.get("juri_decisions_total") or 0)
        jcc = int(r.get("juri_constit_count") or 0)
        just = r.get("justification") or ""
        score = 0
        reasons: list[str] = []

        if jtot >= min_decisions_obsolete_claim and _OBSOLETE_CLAIM_RE.search(just):
            score += 1000
            reasons.append(f"obsolete_mais_vivant({jtot})")
        if jtot >= min_decisions_high:
            score += 500
            reasons.append(f"fort_contentieux({jtot})")
        if include_constit_a_supprimer and jcc >= 1:
            score += 200 + jcc * 10
            reasons.append(f"controle_CC({jcc})")

        if score > 0:
            item = dict(r)
            item["payload_text"] = payloads.get(sid, "")
            item["tension_score"] = score
            item["tension_reasons"] = reasons
            scored.append((score, jtot, item))

    scored.sort(key=lambda x: (-x[0], -x[1]))
    return [x[2] for x in scored]


def run_jurisprudence_pass2(
    *,
    model_name: str = "mistral-large",
    max_budget_usd: float = 0.60,
    limit: int | None = None,
    workers: int = 10,
    code_slugs: list[str] | None = None,
    dry_run: bool = False,
    db_path: Path = DB_PATH,
    on_progress: Callable[[int, int, str, bool, float, str], None] | None = None,
) -> dict:
    """
    Passe 2 chirurgicale en temps réel (parallèle + plafond budgétaire strict) sur les sections
    en tension entre le verdict Passe 1 et les données jurisprudentielles Open Data / Judilibre.
    """
    spec = resolve_model(model_name)
    candidates = select_jurisprudence_pass2_candidates(
        code_slugs=set(code_slugs) if code_slugs else None,
        db_path=db_path,
    )
    if limit is not None:
        candidates = candidates[:limit]

    from scripts.audit_centralite_legi import centrality_db_is_current

    cent_ok = centrality_db_is_current(db_path)
    if not cent_ok:
        print(
            "[CENTRALITÉ] Colonnes de centralité de la base antérieures au correctif de sens : "
            "elles ne sont pas transmises au modèle (« non disponible »).",
            flush=True,
        )

    prepared: list[tuple[BatchItem, int, str, dict]] = []
    for row in candidates:
        base_l = json.loads(row.get("base_legislative_json") or "[]")
        base_summary = ", ".join(base_l[:8]) if base_l else ""
        prev_desc = (
            f"{row['categorie']} ({row['confiance']}%, {row['action_recommandee']}, {row['vehicule_juridique']}) — "
            f"« {(row.get('justification') or '')[:260]} » | Motifs de révision : {', '.join(row['tension_reasons'])}"
        )
        user_prompt = build_user_prompt(
            code_titre=row["code_titre"],
            breadcrumb=row["path"],
            section_id=row["section_id"],
            nb_articles=row["nb_articles"],
            nature_dominante=row["nature_dominante"],
            payload=row["payload_text"],
            truncated=bool(row.get("payload_truncated")),
            base_legislative=base_summary,
            citations_externes_total=int(row.get("citations_externes_total") or 0) if cent_ok else None,
            citations_externes_max=int(row.get("citations_externes_max") or 0) if cent_ok else None,
            juri_decisions_total=int(row.get("juri_decisions_total") or 0),
            juri_admin_count=int(row.get("juri_admin_count") or 0),
            juri_judiciaire_count=int(row.get("juri_judiciaire_count") or 0),
            juri_constit_count=int(row.get("juri_constit_count") or 0),
            empirical_known=True,
            previous_verdict=prev_desc,
        )
        tok = estimate_tokens(user_prompt)
        p_hash = db.hash_text(SYSTEM_PROMPT_V2 + "\n---\n" + user_prompt)
        prepared.append(
            (
                BatchItem(custom_id=row["section_id"], system_prompt=SYSTEM_PROMPT_V2, user_prompt=user_prompt),
                tok,
                p_hash,
                row,
            )
        )

    # Estimer et pré-sélectionner pour rester dans max_budget_usd
    selected: list[tuple[BatchItem, int, str, dict]] = []
    est_acc = 0.0
    for entry in prepared:
        c = _estimate_item_cost(spec, entry[1], is_batch=False)
        if max_budget_usd is not None and est_acc + c > max_budget_usd and selected:
            break
        selected.append(entry)
        est_acc += c

    if dry_run or not selected:
        return {
            "dry_run": dry_run,
            "model": spec.display_name,
            "total_candidates": len(candidates),
            "selected_sections": len(selected),
            "estimated_cost_usd": est_acc,
            "processed": 0,
            "ok": 0,
            "spent_usd": 0.0,
            "flips": [],
        }

    provider = make_provider(spec)
    run_id = db.create_run(
        label=f"rt_p2_juri_{spec.alias}",
        provider=spec.provider,
        model_alias=spec.alias,
        model_id=spec.model_id,
        mode="realtime",
        pass_num=2,
        grid_version=GRID_VERSION,
        prompt_version=PROMPT_VERSION,
        budget_cap_usd=max_budget_usd,
        notes=f"Passe 2 chirurgicale jurisprudence : {len(selected)}/{len(candidates)} candidats (workers={workers})",
        db_path=db_path,
    )

    spent = 0.0
    ok_count = 0
    processed = 0
    stopped_budget = False
    flips: list[dict] = []
    lock = threading.Lock()
    stop_event = threading.Event()

    def _worker(entry: tuple[BatchItem, int, str, dict]) -> None:
        nonlocal spent, ok_count, processed, stopped_budget
        item, _tok, p_hash, orig = entry
        if stop_event.is_set():
            return
        resp = provider.call_realtime(item)
        if not resp.ok and resp.error and "HTTP 402" in resp.error:
            stop_event.set()
        valid, norm, verr = validate_classification(resp.parsed) if resp.ok else (False, None, resp.error)
        with lock:
            spent += resp.cost_usd
            processed += 1
            if valid and norm:
                ok_count += 1
                if norm["categorie"] != orig["categorie"]:
                    flips.append({
                        "section_id": orig["section_id"],
                        "code_slug": orig["code_slug"],
                        "title": orig["title"],
                        "old_cat": orig["categorie"],
                        "new_cat": norm["categorie"],
                        "new_act": norm["action_recommandee"],
                        "juri": int(orig.get("juri_decisions_total") or 0),
                        "cc": int(orig.get("juri_constit_count") or 0),
                        "reasons": orig["tension_reasons"],
                    })
            if max_budget_usd is not None and spent >= max_budget_usd:
                stopped_budget = True
                stop_event.set()
            db.insert_classification(
                run_id=run_id,
                section_id=item.custom_id,
                pass_num=2,
                provider=spec.provider,
                model_used=resp.model_used,
                normalized=norm,
                raw_response=resp.raw_content,
                tokens_in=resp.tokens_in,
                tokens_out=resp.tokens_out,
                cache_read_tokens=resp.cache_read_tokens,
                cache_write_tokens=resp.cache_write_tokens,
                cost_usd=resp.cost_usd,
                latency_s=resp.latency_s,
                error=None if valid else (verr or resp.error),
                prompt_hash=p_hash,
                db_path=db_path,
            )
            cur_idx = processed
            cur_spent = spent
        if on_progress:
            tag = (
                f"{orig['categorie']}->{norm['categorie']} ({norm['confiance']}%, juri={orig.get('juri_decisions_total',0)})"
                if norm
                else f"ERR: {verr}"
            )
            on_progress(cur_idx, len(selected), item.custom_id, valid, cur_spent, tag)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = [ex.submit(_worker, e) for e in selected]
        for fut in as_completed(futs):
            fut.result()

    db.end_run(run_id, db_path=db_path)
    return {
        "dry_run": False,
        "run_id": run_id,
        "model": spec.display_name,
        "total_candidates": len(candidates),
        "selected_sections": len(selected),
        "processed": processed,
        "ok": ok_count,
        "spent_usd": spent,
        "stopped_by_budget": stopped_budget,
        "flips": flips,
    }
