#!/usr/bin/env python3
"""
Pack Option A (~20 $ — 100 % Claude Sonnet V3.5, Batch -50 % + Prompt Caching + Leviers locaux V4.8)
====================================================================================================
Couvre les 8 codes prioritaires suivants (classés par impact économique / finances publiques) :
  1. code_travail            — Emploi, seuils sociaux, CDD/CDI, licenciement, CSE (~8,50 $)
  2. code_energie            — Coût électricité, nucléaire/EnR, autorisations (~4,00 $)
  3. code_fonction_publique  — Masse salariale publique, statuts, rigidités RH (~2,60 $)
  4. livre_proc_fiscales     — Contrôles DGFIP, sécurité juridique PME (complète le CGI) (~1,50 $)
  5. code_douanes            — Formalités import/export, fret, accises (~1,15 $)
  6. code_cgppp              — Cessions d'actifs publics, domaine de l'État (~1,05 $)
  7. code_artisanat          — Qualifications obligatoires, rentes corporatistes (~0,50 $)
  8. code_crpa               — Relations public-administration, simplification (~0,38 $)

Leviers activés par défaut (0 $ local, zéro perte de qualité) :
  - `skip_overseas=True`        (exclut les sections/compteurs Outre-mer redondants)
  - `merge_small_sections=True` (fusionne micro-sections sœurs d'un même chapitre, jamais L. + R.)
  - Prompt & Schéma V3.5 (`impact_economique`, `public_impacte`, `proposition_concrete`, `RENDRE_SUPPLETIF`,
    filtre UE/surtransposition, alertes V4 linter + flou + centralité + jurisprudence)
  - `effort="medium"`, `max_tokens=1600`, garde-fou anti-décret captif

Usage (dès la sortie de Sonnet 5.6 — ou sur Sonnet 5.5 dès maintenant) :
  python scripts/run_pack_option_a_20usd.py --dry-run
  python scripts/run_pack_option_a_20usd.py --smoke-test --model-id claude-sonnet-5-6
  python scripts/run_pack_option_a_20usd.py --submit --model-id claude-sonnet-5-6
  python scripts/run_pack_option_a_20usd.py --status
  python scripts/run_pack_option_a_20usd.py --collect
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv(PROJECT_ROOT / ".env")

from pipeline import db, orchestrator, reporting
from pipeline.codes import CODES
from pipeline.config import BATCHES_DIR, DB_PATH, GRID_VERSION, MODELS, PROMPT_VERSION
from pipeline.extractor import _legitext_folder, get_extracted_root
from pipeline.prompting import validate_classification
from pipeline.providers import make_provider

DEFAULT_LEGI_TAR = PROJECT_ROOT / "extracted" / "Freemium_legi_global_20261108-140000.tar.gz"

OPTION_A_SLUGS: list[str] = [
    "code_travail",
    "code_energie",
    "code_fonction_publique",
    "livre_proc_fiscales",
    "code_douanes",
    "code_cgppp",
    "code_artisanat",
    "code_crpa",
]

STATE_FILE = BATCHES_DIR / "pack_option_a_state.json"
MAX_CHUNK = 5000
# Calibré sur run_id=15 (Option C V3.5 Sonnet 5.5 Batch : out=539, cache_read=8691)
CALIBRATED_OUT_TOKENS = 560
CALIBRATED_CACHE_READ = 8691


def _resolve_sonnet_spec(model_id: str | None):
    base = MODELS["claude-sonnet"]
    if not model_id or model_id == base.model_id:
        return base
    return replace(
        base,
        model_id=model_id,
        display_name=f"Claude Sonnet ({model_id})",
    )


def _estimate_calibrated_cost(spec, prepared: list[tuple]) -> float:
    return sum(
        spec.compute_cost(
            tokens_in=tok_in,
            tokens_out=CALIBRATED_OUT_TOKENS,
            cache_read_tokens=CALIBRATED_CACHE_READ,
            cache_write_tokens=0,
            is_batch=True,
        )
        for _, tok_in, _ in prepared
    )


def ensure_codes_extracted(slugs: list[str], tar_path: Path = DEFAULT_LEGI_TAR) -> list[str]:
    """Extrait automatiquement depuis le .tar.gz LEGI local tout code cible manquant sur disque."""
    missing_ids: dict[str, str] = {}
    for sl in slugs:
        lid = CODES[sl]["legitext_id"]
        folder = _legitext_folder(lid)
        if not (folder / "article").exists():
            missing_ids[lid] = sl
    if not missing_ids:
        return []
    if not tar_path.exists():
        raise FileNotFoundError(
            f"Codes manquants sur disque ({list(missing_ids.values())}) et archive LEGI introuvable : {tar_path}"
        )
    print(
        f"[Option A · Extract] Extraction automatique de {len(missing_ids)} codes manquants "
        f"({', '.join(missing_ids.values())}) depuis {tar_path.name}...",
        flush=True,
    )
    out_base = PROJECT_ROOT / "extracted"
    t0 = time.time()
    n_files = 0
    wanted_markers = tuple(f"/{lid}/" for lid in missing_ids)
    with tarfile.open(tar_path, "r|gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = member.name
            if "/code_en_vigueur/" not in name:
                continue
            if any(m in name for m in wanted_markers):
                dest = out_base / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = tar.extractfile(member)
                if src is not None:
                    dest.write_bytes(src.read())
                    n_files += 1
                    if n_files % 5000 == 0:
                        print(f"  [Extract] {n_files:,} XML extraits ({time.time()-t0:.1f}s)", flush=True)
    print(f"[Option A · Extract] Terminé : {n_files:,} XML extraits en {time.time()-t0:.1f}s.", flush=True)
    return list(missing_ids.values())


def _prepare_pack(slugs: list[str], db_path: Path = DB_PATH) -> tuple[list[tuple], int, dict[str, int]]:
    ensure_codes_extracted(slugs)
    db.init_db(db_path)
    prepared, empty_shells = orchestrator.prepare_items_for_slugs(
        slugs,
        pass_num=1,
        skip_already_done=True,
        skip_overseas=True,
        merge_small_sections=True,
        db_path=db_path,
    )
    # Compter par code depuis SQLite
    with db.connect(db_path) as c:
        sids = [it.custom_id for it, _, _ in prepared]
        by_code: Counter[str] = Counter()
        for i in range(0, len(sids), 500):
            chunk = sids[i : i + 500]
            q = f"SELECT code_slug FROM sections WHERE section_id IN ({','.join('?' for _ in chunk)})"
            for r in c.execute(q, chunk).fetchall():
                by_code[r["code_slug"]] += 1
    return prepared, empty_shells, dict(by_code)


def cmd_dry_run(spec, slugs: list[str], max_budget: float, db_path: Path = DB_PATH) -> int:
    print(f"[Option A · Dry-Run] Modèle : {spec.display_name} ({spec.model_id})")
    print(f"[Option A · Dry-Run] Codes ciblés ({len(slugs)}) : {', '.join(slugs)}")
    print("[Option A · Dry-Run] Préparation locale (skip_overseas=True, merge_small_sections=True, skip_already_done=True)...")
    prepared, empties, by_code = _prepare_pack(slugs, db_path=db_path)
    est_cost = _estimate_calibrated_cost(spec, prepared)
    print(f"\n  Blocs à soumettre : {len(prepared):,} (coquilles vides ignorées : {empties})")
    for sl in slugs:
        cnt = by_code.get(sl, 0)
        print(f"    - {sl:<24} : {cnt:>5} blocs")
    print(f"\n  Coût estimé calibré V3.5 (Batch -50 % + Cache 99,9 %) : ${est_cost:.2f} (plafond sécurité : ${max_budget:.2f})")
    if est_cost > max_budget:
        print(f"  [ALERTE] L'estimation (${est_cost:.2f}) dépasse le plafond (${max_budget:.2f}).")
        print("           Ajustez --max-budget-usd ou retirez un code avec --codes.")
    else:
        print("  [OK] Dans le budget ! Aucun appel API envoyé (mode --dry-run).")
    return 0


def cmd_smoke_test(spec, effort: str, db_path: Path = DB_PATH) -> int:
    ensure_codes_extracted(["code_crpa"])
    print(f"[Option A · Smoke-Test] Test temps réel (1 bloc code_crpa) sur {spec.model_id} (effort={effort})...")
    prepared, _ = orchestrator.prepare_items_for_slugs(
        ["code_crpa"],
        pass_num=1,
        skip_already_done=True,
        limit=1,
        skip_overseas=True,
        merge_small_sections=True,
        db_path=db_path,
    )
    if not prepared:
        print("Aucune section disponible pour le smoke-test.")
        return 1
    item, est_tok, _ = prepared[0]
    provider = make_provider(spec)
    resp = provider.call_realtime(item, max_tokens=1600)
    print(f"  ok={resp.ok} | model={resp.model_used} | in={resp.tokens_in} out={resp.tokens_out} cache_r={resp.cache_read_tokens} | cost=${resp.cost_usd:.5f}")
    if not resp.ok:
        print(f"  ERREUR : {resp.error}")
        return 1
    valid, norm, verr = validate_classification(resp.parsed)
    print(f"  validate_classification : valid={valid} | err={verr}")
    if norm:
        print(
            f"  Verdict : cat={norm['categorie']} | action={norm['action_recommandee']} | "
            f"veh={norm['vehicule_juridique']} | impact={norm['impact_economique']}/5 | "
            f"bur={norm['score_bureaucratie']}/5 | public={norm['public_impacte']}"
        )
        print(f"  Proposition : {norm['proposition_concrete'][:180]}")
    return 0 if valid else 1


def cmd_submit(spec, slugs: list[str], max_budget: float, effort: str, db_path: Path = DB_PATH) -> int:
    prepared, empties, by_code = _prepare_pack(slugs, db_path=db_path)
    if not prepared:
        print("[Option A] Tous les blocs de ces codes sont déjà classifiés en base.")
        return 0
    est_cost = _estimate_calibrated_cost(spec, prepared)
    print(f"[Option A · Submit] {len(prepared):,} blocs | coût estimé : ${est_cost:.2f} (plafond : ${max_budget:.2f})")
    if est_cost > max_budget:
        raise RuntimeError(
            f"Abandon sécurité : estimation ${est_cost:.2f} > plafond --max-budget-usd=${max_budget:.2f}."
        )

    provider = make_provider(spec)
    run_id = db.create_run(
        label=f"pack_option_a_{spec.model_id}_{len(slugs)}codes",
        provider=spec.provider,
        model_alias=spec.alias,
        model_id=spec.model_id,
        mode="batch",
        pass_num=1,
        grid_version=GRID_VERSION,
        prompt_version=PROMPT_VERSION,
        budget_cap_usd=max_budget,
        notes=f"Option A 100% Sonnet (skip_overseas=True, merge_small_sections=True, effort={effort}) slugs={','.join(slugs)}",
        db_path=db_path,
    )

    submitted = []
    for idx in range(0, len(prepared), MAX_CHUNK):
        chunk = prepared[idx : idx + MAX_CHUNK]
        batch_items = [c[0] for c in chunk]
        chunk_est = _estimate_calibrated_cost(spec, chunk)
        display = f"pack_option_a_run{run_id}_part{idx // MAX_CHUNK + 1}"
        info = provider.submit_batch(
            batch_items,
            display_name=display,
            max_tokens=1600,
            effort=effort,
        )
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
            "estimated_cost_usd": round(chunk_est, 3),
            "status": info.status,
        })
        print(f"  Batch soumis : {info.external_batch_id} ({len(batch_items):,} blocs, ~${chunk_est:.2f})")

    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps(
            {
                "submitted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "run_id": run_id,
                "model_id": spec.model_id,
                "effort": effort,
                "slugs": slugs,
                "by_code": by_code,
                "total_items": len(prepared),
                "estimated_cost_usd": round(est_cost, 3),
                "batches": submitted,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[Option A] État enregistré -> {STATE_FILE}")
    print("           Suivez l'avancement avec : python scripts/run_pack_option_a_20usd.py --status")
    return 0


def _load_state() -> dict:
    if not STATE_FILE.exists():
        raise FileNotFoundError(f"Aucun batch Option A trouvé ({STATE_FILE}). Lancez d'abord --submit.")
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def cmd_status() -> int:
    st = _load_state()
    spec = _resolve_sonnet_spec(st["model_id"])
    provider = make_provider(spec)
    print(f"[Option A · Status] run_id={st['run_id']} | model={st['model_id']} | soumis le {st['submitted_at']}")
    all_ended = True
    for b in st["batches"]:
        info = provider.get_batch_status(b["external_batch_id"])
        print(
            f"  {b['external_batch_id']} | status={info.status} | "
            f"succeeded={info.succeeded}/{info.total} | errored={info.errored}"
        )
        if info.status != "ended":
            all_ended = False
    if all_ended:
        print("\n  Tous les batches sont terminés ! Lancez : python scripts/run_pack_option_a_20usd.py --collect")
    return 0


def cmd_collect(db_path: Path = DB_PATH) -> int:
    st = _load_state()
    spec = _resolve_sonnet_spec(st["model_id"])
    provider = make_provider(spec)
    run_id = int(st["run_id"])

    with db.connect(db_path) as c:
        base_l_map = {
            r["section_id"]: bool(json.loads(r["base_legislative_json"] or "[]"))
            for r in c.execute("SELECT section_id, base_legislative_json FROM sections").fetchall()
        }

    total_ok = 0
    total_err = 0
    total_cost = 0.0
    for b in st["batches"]:
        bid = b["external_batch_id"]
        info = provider.get_batch_status(bid)
        if info.status != "ended":
            print(f"  [EN COURS] {bid} : {info.status} ({info.succeeded}/{info.total}) — réessayez plus tard.")
            return 1
        results = provider.collect_batch_results(bid)
        batch_cost = 0.0
        for resp in results:
            has_bl = base_l_map.get(resp.custom_id, False)
            valid, norm, verr = (
                validate_classification(resp.parsed, has_base_legislative=has_bl)
                if resp.ok
                else (False, None, resp.error)
            )
            batch_cost += resp.cost_usd
            if valid:
                total_ok += 1
            else:
                total_err += 1
            db.insert_classification(
                run_id=run_id,
                section_id=resp.custom_id,
                pass_num=1,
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
                prompt_hash=f"batch:{bid}",
                db_path=db_path,
            )
        total_cost += batch_cost
        db.update_batch_status(bid, status="collected", actual_cost_usd=batch_cost, db_path=db_path)
        print(f"  Collecté {bid} : coût réel ${batch_cost:.2f}")

    print(f"\n[Option A · Collect] Ingéré : {total_ok:,} OK | {total_err} erreurs | coût total réel : ${total_cost:.2f}")
    print("[Option A · Collect] Reconstruction des artefacts (PDFs + docs/index.html + CSV/JSON)...")
    reporting.build_publish_artifacts(db_path=db_path)

    print("[Option A · Collect] Exécution de audit_coherence.py --strict...")
    r = subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / "audit_coherence.py"), "--strict"])
    return r.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Lancement Pack Option A (~20 $, 100 % Sonnet V3.5).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Simulation exacte à 0 $ (mode par défaut).")
    mode.add_argument("--smoke-test", action="store_true", help="Teste 1 bloc en temps réel (~0,01 $).")
    mode.add_argument("--submit", action="store_true", help="Soumet le lot Batch API (~19–20 $).")
    mode.add_argument("--status", action="store_true", help="Vérifie l'avancement du batch soumis.")
    mode.add_argument("--collect", action="store_true", help="Collecte, ingère, reconstruit le site et audite --strict.")
    parser.add_argument("--model-id", default=MODELS["claude-sonnet"].model_id, help="ID exact du modèle Anthropic (ex. claude-sonnet-5-6).")
    parser.add_argument("--effort", default="medium", choices=["low", "medium", "high"], help="Niveau de raisonnement Claude.")
    parser.add_argument("--max-budget-usd", type=float, default=22.0, help="Plafond de sécurité en USD avant soumission.")
    parser.add_argument("--codes", nargs="*", default=OPTION_A_SLUGS, help="Liste personnalisée de codes.")
    args = parser.parse_args()

    spec = _resolve_sonnet_spec(args.model_id)
    if args.smoke_test:
        return cmd_smoke_test(spec, args.effort)
    if args.submit:
        return cmd_submit(spec, list(args.codes), args.max_budget_usd, args.effort)
    if args.status:
        return cmd_status()
    if args.collect:
        return cmd_collect()
    return cmd_dry_run(spec, list(args.codes), args.max_budget_usd)


if __name__ == "__main__":
    sys.exit(main())
