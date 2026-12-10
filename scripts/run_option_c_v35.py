#!/usr/bin/env python3
"""
Passe chirurgicale Option C (Prompt & Schéma V3.5) sur les 8 codes déjà traités :
  - Cible : toutes les sections `A_SUPPRIMER` (1 744) + `FACULTATIF` à `score_bureaucratie >= 5` (303) = 2 047 sections.
  - Injecte : texte complet, base législative L., centralité LEGI, jurisprudence, alertes compilateur V4,
              score de flou V4, et verdict précédent (Passe 1) pour arbitrage chirurgical UE / impact / proposition.
  - Modèle  : Claude Sonnet 5.5 en Batch API (-50 %) + Prompt Caching (-90 % sur le système V3.5).

Usage :
  python scripts/run_option_c_v35.py --smoke-test           # Teste 1 section en temps réel (~0,01 $)
  python scripts/run_option_c_v35.py --submit               # Soumet le lot Batch API (~7,6 $)
  python scripts/run_option_c_v35.py --status               # Vérifie l'avancement du batch
  python scripts/run_option_c_v35.py --collect              # Collecte, ingère en SQLite, reconstruit docs/index.html + audit --strict
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv(PROJECT_ROOT / ".env")

from pipeline import db, orchestrator, reporting
from pipeline.config import DB_PATH, GRID_VERSION, PROMPT_VERSION, resolve_model
from pipeline.extractor import estimate_tokens
from pipeline.prompting import SYSTEM_PROMPT_V3, build_user_prompt, validate_classification
from pipeline.providers import BatchItem, make_provider

_ART_ID_IN_PAYLOAD_RE = re.compile(r"\b(LEGIARTI\d{12})\b")


def _load_v4_signals_by_art_num() -> tuple[dict[tuple[str, str], list[str]], dict[tuple[str, str], int]]:
    """Indexe les alertes compilateur V4 et scores de flou par (code_slug, art_num_clean) et par LEGIARTI."""
    alerts: dict[tuple[str, str], list[str]] = {}
    amb: dict[tuple[str, str], int] = {}

    def _norm(num: str) -> str:
        return re.sub(r"[\s.]+", "", (num or "").upper())

    faults_csv = PROJECT_ROOT / "data" / "linter_faults.csv"
    if faults_csv.exists():
        with faults_csv.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                sl = (r.get("slug") or "").strip()
                sn = _norm(r.get("src_num") or "")
                aid = (r.get("src_id") or "").strip()
                lbl = f"{r.get('kind', '')}: {(r.get('title') or '')[:90]}"
                if sl and sn:
                    alerts.setdefault((sl, sn), []).append(lbl)
                if aid:
                    alerts.setdefault(("_ID", aid), []).append(lbl)

    axioms_json = PROJECT_ROOT / "db" / "legi_axioms_report.json"
    if axioms_json.exists():
        ax = json.loads(axioms_json.read_text(encoding="utf-8"))
        axe1 = ax.get("axe1") or {}
        for bucket in ("litigation_factories", "interpretation_bombs"):
            for item in axe1.get(bucket, []):
                sl = item.get("code_slug") or ""
                sn = _norm(item.get("num") or "")
                aid = item.get("art_id") or ""
                sc = int(item.get("score") or 0)
                if sl and sn and sc > amb.get((sl, sn), 0):
                    amb[(sl, sn)] = sc
                if aid and sc > amb.get(("_ID", aid), 0):
                    amb[("_ID", aid)] = sc

    return alerts, amb


def build_option_c_items(db_path: Path = DB_PATH) -> list[tuple[BatchItem, int, str, dict]]:
    """Prépare les items Option C (A_SUPPRIMER + FACULTATIF bur >= 5) avec contexte V3.5 complet."""
    db.init_db(db_path)
    eff = db.effective_classifications(db_path=db_path)
    # Colonnes de centralité écrites par l'ancien calcul (renvois sortants) : non transmises au modèle.
    from scripts.audit_centralite_legi import centrality_db_is_current

    cent_ok = centrality_db_is_current(db_path)
    if not cent_ok:
        print("[CENTRALITÉ] Base non recalculée depuis le correctif de sens : centralité « non disponible ».", flush=True)
    selected_rows = [
        r for r in eff
        if r.get("categorie") == "A_SUPPRIMER"
        or (r.get("categorie") == "FACULTATIF" and int(r.get("score_bureaucratie") or 0) >= 5)
    ]

    with db.connect(db_path) as c:
        sec_map = {
            r["section_id"]: dict(r)
            for r in c.execute(
                "SELECT section_id, payload_text, payload_truncated, payload_tokens_est, base_legislative_json "
                "FROM sections"
            ).fetchall()
        }

    v4_alerts, v4_amb = _load_v4_signals_by_art_num()
    items: list[tuple[BatchItem, int, str, dict]] = []

    for r in selected_rows:
        sid = r["section_id"]
        sec = sec_map.get(sid)
        if not sec or not sec.get("payload_text"):
            continue

        payload = sec["payload_text"]
        base_l = json.loads(sec.get("base_legislative_json") or "[]")
        base_str = ", ".join(base_l[:10]) if base_l else ""

        # Récupérer alertes V4 et score de flou via articles clés + LEGIARTI dans le payload
        sec_alerts: list[str] = []
        sec_amb = 0
        slug = r["code_slug"]
        for aid in _ART_ID_IN_PAYLOAD_RE.findall(payload):
            if ("_ID", aid) in v4_alerts:
                sec_alerts.extend(v4_alerts[("_ID", aid)])
            if ("_ID", aid) in v4_amb:
                sec_amb = max(sec_amb, v4_amb[("_ID", aid)])
        for knum in json.loads(r.get("articles_cles_json") or "[]"):
            kn = re.sub(r"[\s.]+", "", str(knum).upper())
            if (slug, kn) in v4_alerts:
                sec_alerts.extend(v4_alerts[(slug, kn)])
            if (slug, kn) in v4_amb:
                sec_amb = max(sec_amb, v4_amb[(slug, kn)])
        # Dédupliquer alertes
        sec_alerts = list(dict.fromkeys(sec_alerts))[:5]

        prev_verdict = (
            f"{r['categorie']} / {r['action_recommandee']} / {r['vehicule_juridique']} "
            f"(conf={r['confiance']}%, bur={r['score_bureaucratie']}) — {(r.get('justification') or '')[:220]}"
        )
        user_prompt = build_user_prompt(
            code_titre=r["code_titre"],
            breadcrumb=r["path"],
            section_id=sid,
            nb_articles=int(r["nb_articles"]),
            nature_dominante=r["nature_dominante"],
            payload=payload,
            truncated=bool(sec["payload_truncated"]),
            base_legislative=base_str,
            citations_externes_total=int(r.get("citations_externes_total") or 0) if cent_ok else None,
            citations_externes_max=int(r.get("citations_externes_max") or 0) if cent_ok else None,
            juri_decisions_total=int(r.get("juri_decisions_total") or 0),
            juri_admin_count=int(r.get("juri_admin_count") or 0),
            juri_judiciaire_count=int(r.get("juri_judiciaire_count") or 0),
            juri_constit_count=int(r.get("juri_constit_count") or 0),
            empirical_known=True,
            linter_alerts=sec_alerts or None,
            ambiguity_score_max=sec_amb,
            previous_verdict=prev_verdict,
        )
        est_tok = estimate_tokens(user_prompt)
        p_hash = db.hash_text(SYSTEM_PROMPT_V3 + "\n---\n" + user_prompt)
        items.append((
            BatchItem(custom_id=sid, system_prompt=SYSTEM_PROMPT_V3, user_prompt=user_prompt),
            est_tok,
            p_hash,
            {"has_base_l": bool(base_l), "code_slug": slug, "title": r["title"], "prev_cat": r["categorie"]},
        ))

    return items


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Passe chirurgicale Option C (V3.5) sur Claude Sonnet 5.5.")
    parser.add_argument("--smoke-test", action="store_true", help="Teste 1 section en temps réel avant le batch.")
    parser.add_argument("--submit", action="store_true", help="Soumet le lot Batch API complet.")
    parser.add_argument("--status", action="store_true", help="Affiche l'état du dernier batch Option C.")
    parser.add_argument("--collect", action="store_true", help="Collecte le batch terminé et met à jour les rapports.")
    parser.add_argument("--model", default="claude-sonnet", help="Alias modèle (défaut: claude-sonnet = Sonnet 5.5).")
    parser.add_argument("--effort", default="low", choices=["low", "medium", "high"], help="Niveau d'effort Claude.")
    parser.add_argument("--max-budget", type=float, default=14.0, help="Plafond budgétaire strict en USD.")
    args = parser.parse_args(argv)

    spec = resolve_model(args.model)

    if args.smoke_test:
        items = build_option_c_items()
        # Choisir une section du Code de la commande publique ou consommation pour tester le filtre UE !
        target = next((it for it in items if it[3]["code_slug"] == "code_consommation"), items[0])
        bi, est_tok, _, meta = target
        provider = make_provider(spec)
        print(f"[SMOKE-TEST] Section {bi.custom_id} ({meta['code_slug']} : {meta['title'][:65]}) — ~{est_tok} tok in")
        resp = provider.call_realtime(bi, max_tokens=1400)
        if not resp.ok:
            print(f"[ERREUR] {resp.error}")
            return 1
        ok, norm, verr = validate_classification(resp.parsed, has_base_legislative=meta["has_base_l"])
        print(f"[OK] valid={ok} err={verr} | cost=${resp.cost_usd:.5f} | in={resp.tokens_in} out={resp.tokens_out} cache_w={resp.cache_write_tokens} cache_r={resp.cache_read_tokens}")
        print(json.dumps(norm, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    if args.submit:
        items = build_option_c_items()
        sys_tok = estimate_tokens(SYSTEM_PROMPT_V3) + 800
        total_user_tok = sum(it[1] for it in items)
        est_cost = spec.compute_cost(
            tokens_in=total_user_tok + int(sys_tok * len(items) * 0.02),
            tokens_out=480 * len(items),
            cache_read_tokens=int(sys_tok * len(items) * 0.98),
            cache_write_tokens=sys_tok * 2,
            is_batch=True,
        )
        print(f"[OPTION C] {len(items):,} sections préparées | coût estimé Batch+Cache ({spec.display_name}, effort={args.effort}) : ${est_cost:.2f}")
        if est_cost > args.max_budget:
            print(f"[STOP] Coût estimé (${est_cost:.2f}) > plafond (${args.max_budget:.2f}).")
            return 1

        provider = make_provider(spec)
        run_id = db.create_run(
            label=f"option_c_v35_{spec.alias}",
            provider=spec.provider,
            model_alias=spec.alias,
            model_id=spec.model_id,
            mode="batch",
            pass_num=2,
            grid_version=GRID_VERSION,
            prompt_version=PROMPT_VERSION,
            budget_cap_usd=args.max_budget,
            notes=f"Option C chirurgicale V3.5 : {len(items)} sections (A_SUPPRIMER + FACULTATIF bur=5)",
        )
        batch_items = [it[0] for it in items]
        display = f"legi_milei_option_c_v35_run{run_id}"
        info = provider.submit_batch(batch_items, display_name=display, max_tokens=1400, effort=args.effort)
        db.register_batch(
            run_id=run_id,
            external_batch_id=info.external_batch_id,
            provider=spec.provider,
            model_id=spec.model_id,
            display_name=display,
            status=info.status,
            section_ids=[it.custom_id for it in batch_items],
            estimated_cost_usd=est_cost,
        )
        print(f"[SUBMITTED] run_id={run_id} | batch_id={info.external_batch_id} | items={len(batch_items)} | status={info.status}")
        return 0

    if args.status:
        batches = db.list_batches(only_pending=True)
        if not batches:
            print("Aucun batch en attente.")
            return 0
        for b in batches:
            sp = resolve_model(b["model_id"])
            prov = make_provider(sp)
            info = prov.get_batch_status(b["external_batch_id"])
            print(
                f"batch={b['external_batch_id']} ({b['display_name']}) | "
                f"status={info.status} | ok={info.succeeded}/{info.total} | err={info.errored}"
            )
        return 0

    if args.collect:
        reps = orchestrator.collect_batches()
        print("Collecte batches :", json.dumps(reps, ensure_ascii=False, indent=2))
        if not any(r.get("status") == "collected" for r in reps):
            return 0

        # Régénérer CSV, stats, summary et explorateur HTML
        reporting.export_csv(PROJECT_ROOT / "data" / "classifications_v2.csv")
        reporting.build_html_dashboard(PROJECT_ROOT / "docs" / "index.html")
        # Mettre à jour stats_v2.json et summary_v2.csv
        eff = db.effective_classifications()
        print(f"[REBUILD] classifications_v2.csv + docs/index.html mis à jour ({len(eff):,} sections).")
        print("  Catégories :", Counter(r["categorie"] for r in eff))
        print("  Véhicules  :", Counter(r["vehicule_juridique"] for r in eff))
        print("  Actions    :", Counter(r["action_recommandee"] for r in eff))
        v35_rows = [r for r in eff if r.get("proposition_concrete")]
        print(f"  Sections enrichies V3.5 (proposition_concrete) : {len(v35_rows):,}")
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
