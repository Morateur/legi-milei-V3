#!/usr/bin/env python3
"""
CLI unifiée legi-milei v2 — Simplification du droit français par LLM (Claude & Gemini).

Commandes principales :
  estimate      Estimer le coût exact par modèle, par vague et pour votre budget (ex: --budget 30)
  cartograph    Cartographier les sections LEGI d'un ou plusieurs codes (corrige les oublis v1)
  run           Lancer un run temps réel (calibration / test sur N sections avec plafond $)
  submit-batch  Soumettre un job Batch API (-50% + Prompt Caching) sous plafond budgétaire
  batches       Afficher le statut des jobs Batch API enregistrés
  collect       Collecter et ingérer les résultats des jobs Batch API terminés
  escalate      Lancer la Passe 2 (modèle frontier) sur les sections ambiguës/stratégiques de la Passe 1
  status        Afficher l'état global de la base v2 et la dépense cumulée
  compare-v1    Comparer les résultats v2 contre la baseline v1 (Mistral Small 4)
  report        Exporter CSV, Dashboard HTML interactif et/ou rapports PDF
"""
from __future__ import annotations
import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

from pipeline import codes as _codes
from pipeline import db, diff_v1, extractor, orchestrator, planner, publish, reporting, requalify
from pipeline.config import MODELS, PROJECT_ROOT, WAVES, resolve_model

load_dotenv(PROJECT_ROOT / ".env")
console = Console()


def cmd_estimate(args: argparse.Namespace) -> int:
    slugs = _codes.resolve_targets(args.targets)
    budget = args.budget

    # 1. Comparatif tous modèles
    t = Table(title=f"Estimation API — {len(slugs)} code(s) | Budget cible : ${budget:.2f}")
    t.add_column("Alias", style="cyan")
    t.add_column("Modèle")
    t.add_column("Batch + Cache", justify="right", style="bold green")
    t.add_column("Temps réel + Cache", justify="right")
    t.add_column("Temps réel sans Cache", justify="right", style="dim")
    t.add_column(f"Couvert avec ${budget:.0f}", justify="right", style="yellow")

    for row in planner.compare_all_models(slugs):
        c_bc = row["cost_batch_cache_usd"]
        cov = min(100.0, (budget / c_bc) * 100.0) if c_bc > 0 else 100.0
        t.add_row(
            row["model_alias"],
            row["model"],
            f"${c_bc:.2f}",
            f"${row['cost_realtime_cache_usd']:.2f}",
            f"${row['cost_realtime_nocache_usd']:.2f}",
            f"{cov:.1f}%",
        )
    console.print(t)

    # 2. Découpage par vagues pour le modèle choisi
    spec = resolve_model(args.model)
    wt = Table(title=f"Découpage par vagues — {spec.display_name} (Batch + Cache)")
    wt.add_column("Vague", style="cyan")
    wt.add_column("Codes", justify="right")
    wt.add_column("Sections", justify="right")
    wt.add_column("Batch + Cache", justify="right", style="green")
    wt.add_column("Description")
    cum = 0.0
    for w in planner.estimate_waves(args.model):
        cum += w["cost_batch_cache_usd"]
        wt.add_row(
            w["wave"],
            str(w["codes"]),
            f"{w['sections']:,}",
            f"${w['cost_batch_cache_usd']:.2f}",
            w["titre"],
        )
    wt.add_row("TOTAL", "69", "42,243", f"[bold]${cum:.2f}[/bold]", "Intégralité du droit codifié")
    console.print(wt)

    # 3. Scénario hybride 2 passes optimal pour le budget
    hyb = planner.plan_hybrid_budget(budget, pass1_model="claude-haiku", pass2_model="claude-sonnet")
    console.print(
        f"\n[bold]Recommandation hybride 2 passes pour ${budget:.2f} (Claude Batch + Cache) :[/bold]\n"
        f"  • Passe 1 ({hyb['pass1_model']}) sur 100% des 69 codes ({hyb['pass1_sections']:,} sections) : "
        f"[green]${hyb['pass1_cost_usd']:.2f}[/green]\n"
        f"  • Passe 2 ({hyb['pass2_model']}) sur les ~{hyb['pass2_sections_est']:,} sections les plus critiques "
        f"({hyb['pass2_coverage_pct']:.1f}% du droit) : [green]${hyb['remaining_for_pass2_usd']:.2f}[/green]\n"
    )
    return 0


def cmd_cartograph(args: argparse.Namespace) -> int:
    slugs = _codes.resolve_targets(args.targets)
    for slug in slugs:
        out = extractor.cartograph_code(slug)
        console.print(f"[green]OK[/green] {slug} -> {out}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    slugs = _codes.resolve_targets(args.targets)

    def _cb(idx: int, total: int, sid: str, ok: bool, spent: float, msg: str):
        tag = "[green]OK [/green]" if ok else "[red]ERR[/red]"
        console.print(f"[{idx:>4}/{total}] {tag} {sid} | ${spent:.4f} | {msg}")

    res = orchestrator.run_realtime(
        slugs,
        model_name=args.model,
        max_budget_usd=args.max_budget_usd,
        limit=args.limit,
        pass_num=args.pass_num,
        workers=args.workers,
        on_progress=_cb,
    )
    console.print(
        f"\nRun #{res['run_id']} terminé : {res['ok']}/{res['processed']} valides · "
        f"Coût réel : [bold]${res['spent_usd']:.4f}[/bold] · Coquilles vides ignorées : {res['empty_shells']}"
    )
    if res.get("stopped_by_budget"):
        console.print("[yellow]Arrêt préventif : plafond --max-budget-usd atteint.[/yellow]")
    return 0


def cmd_submit_batch(args: argparse.Namespace) -> int:
    slugs = _codes.resolve_targets(args.targets)
    res = orchestrator.submit_batch_for_slugs(
        slugs,
        model_name=args.model,
        max_budget_usd=args.max_budget_usd,
        limit=args.limit,
        pass_num=args.pass_num,
        dry_run=args.dry_run,
    )
    prefix = "[DRY-RUN] " if res["dry_run"] else ""
    console.print(
        f"{prefix}Modèle : [bold]{res['model']}[/bold] | "
        f"Sélectionnées : {res['selected_sections']:,} / {res['candidate_sections']:,} sections "
        f"(ignorées budget : {res['skipped_by_budget']}, coquilles vides : {res['empty_shells']}) | "
        f"Coût estimé Batch+Cache : [green]${res['estimated_cost_usd']:.2f}[/green]"
    )
    for b in res["batches"]:
        console.print(
            f"  → Batch [cyan]{b['external_batch_id']}[/cyan] ({b['items']:,} items, ~${b['estimated_cost_usd']:.2f}, status={b['status']})"
        )
    return 0


def cmd_batches(args: argparse.Namespace) -> int:
    rows = db.list_batches(only_pending=args.pending)
    t = Table(title="Jobs Batch API enregistrés")
    t.add_column("ID externe", style="cyan")
    t.add_column("Provider")
    t.add_column("Modèle")
    t.add_column("Items", justify="right")
    t.add_column("Statut")
    t.add_column("Estimé", justify="right")
    t.add_column("Réel", justify="right", style="green")
    for r in rows:
        t.add_row(
            r["external_batch_id"],
            r["provider"],
            r["model_id"],
            str(r["item_count"]),
            r["status"],
            f"${r['estimated_cost_usd']:.2f}",
            f"${r['actual_cost_usd']:.2f}",
        )
    console.print(t)
    return 0


def cmd_collect(args: argparse.Namespace) -> int:
    reports = orchestrator.collect_batches(external_batch_id=args.batch_id)
    if not reports:
        console.print("Aucun batch en attente à collecter.")
        return 0
    for r in reports:
        console.print(
            f"Batch [cyan]{r['external_batch_id']}[/cyan] -> status={r['status']} | "
            f"ingérés={r['ingested']}/{r['total']} | coût réel=${r['cost_usd']:.4f}"
        )
    return 0


def cmd_escalate(args: argparse.Namespace) -> int:
    prio = _codes.resolve_targets(args.priority) if args.priority else None
    res = orchestrator.submit_pass2_escalation(
        model_name=args.model,
        max_budget_usd=args.max_budget_usd,
        confidence_threshold=args.confidence_threshold,
        priority_slugs=prio,
        dry_run=args.dry_run,
    )
    prefix = "[DRY-RUN] " if res["dry_run"] else ""
    console.print(
        f"{prefix}Escalade Passe 2 ({res['model']}) : "
        f"{res['selected_sections']:,} / {res['total_candidates']:,} candidats retenus | "
        f"Coût estimé : [green]${res['estimated_cost_usd']:.2f}[/green]"
    )
    for b in res["batches"]:
        console.print(f"  → Batch [cyan]{b['external_batch_id']}[/cyan] ({b['items']:,} items)")
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    s = db.global_stats()
    console.print(
        f"[bold]Legi-Milei v2 — État global[/bold]\n"
        f"  Sections classifiées : {s['total_sections']:,} (dont Passe 2 frontier : {s['pass2_sections']:,})\n"
        f"  Coquilles vides (0$) : {s['empty_shells']:,}\n"
        f"  Runs enregistrés     : {s['runs']}\n"
        f"  Dépense API cumulée  : [bold green]${s['total_spent_usd']:.4f}[/bold green]\n"
        f"  Catégories           : {s['categories']}\n"
        f"  Véhicules juridiques : {s['vehicles']}\n"
        f"  Actions recommandées : {s['actions']}"
    )
    return 0


def cmd_compare_v1(args: argparse.Namespace) -> int:
    res = diff_v1.compare_v1_vs_v2(code_slug=args.code)
    console.print(
        f"[bold]Comparaison v1 (Mistral Small 4) vs v2[/bold]\n"
        f"  Sections communes       : {res['matched_sections']:,}\n"
        f"  Taux d'accord catégorie : {res['agreement_pct']:.1f}% ({res['agreement_count']:,})\n"
        f"  Confiance <= 30%        : v1={res['v1_low_conf_count']:,}  ->  v2={res['v2_low_conf_count']:,}\n"
        f"  Drapeau ABROGE faux v1  : {res['v1_abroge_hallucinations']:,} -> 0 en v2\n"
        f"  Matrice de confusion    : {res['confusion']}\n"
        f"  Renversements majeurs   : {len(res['major_flips'])}"
    )
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    if args.csv or (not args.html and not args.pdf):
        p = reporting.export_csv(code_slug=args.code)
        console.print(f"[green]CSV écrit :[/green] {p}")
    if args.html or (not args.csv and not args.pdf):
        p = reporting.build_html_dashboard(code_slug=args.code)
        console.print(f"[green]Dashboard HTML écrit :[/green] {p}")
    if args.pdf:
        if not args.code:
            console.print("[red]Précisez --code <slug> pour générer un PDF.[/red]")
            return 1
        p = reporting.build_pdf_report(args.code)
        console.print(f"[green]PDF écrit :[/green] {p}")
    return 0


def cmd_publish(_args: argparse.Namespace) -> int:
    res = publish.build_publish_artifacts()
    console.print(
        f"[bold green]Artefacts GitHub prêts :[/bold green] {res['codes_count']} code(s), {res['sections_count']:,} sections\n"
        f"  • CSV global : {res['csv']}\n"
        f"  • Synthèse   : {res['summary_csv']}\n"
        f"  • Stats JSON : {res['stats_json']}\n"
        f"  • Pages HTML : {res['dashboard']}\n"
        f"  • PDFs       : {', '.join(res['pdfs'])}"
    )
    return 0


def cmd_requalify(args: argparse.Namespace) -> int:
    res = requalify.requalify_database(code_slug=args.code)
    console.print(
        f"[bold green]Requalification constitutionnelle v3.1 terminée :[/bold green] "
        f"{res['updated']:,} / {res['scanned']:,} classifications mises à jour\n"
        f"  • Transitions       : {res['transitions']}\n"
        f"  • Véhicules (après) : {res['vehicles_after']}"
    )
    return 0


def cmd_review_juri(args: argparse.Namespace) -> int:
    def _cb(idx: int, total: int, sid: str, ok: bool, spent: float, msg: str):
        tag = "[green]OK [/green]" if ok else "[red]ERR[/red]"
        console.print(f"[{idx:>3}/{total}] {tag} {sid} | ${spent:.4f} | {msg}")

    res = orchestrator.run_jurisprudence_pass2(
        model_name=args.model,
        max_budget_usd=args.max_budget_usd,
        limit=args.limit,
        workers=args.workers,
        code_slugs=args.codes,
        dry_run=args.dry_run,
        on_progress=_cb,
    )
    prefix = "[DRY-RUN] " if res.get("dry_run") else ""
    console.print(
        f"\n{prefix}[bold]Passe 2 chirurgicale jurisprudence ({res['model']})[/bold] : "
        f"{res['ok']}/{res['processed']} valides (sélection : {res['selected_sections']}/{res['total_candidates']}) · "
        f"Coût réel : [bold green]${res['spent_usd']:.4f}[/bold green] · "
        f"Renversements de catégorie : [bold]{len(res['flips'])}[/bold]"
    )
    for fl in res["flips"]:
        console.print(
            f"  • {fl['code_slug']} | {fl['old_cat']} -> [bold]{fl['new_cat']}[/bold] ({fl['new_act']}) "
            f"| juri={fl['juri']} (CC={fl['cc']}) | {fl['title'][:60]}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="legi_milei.py", description="Legi-Milei v2 CLI (Claude & Gemini)")
    sub = p.add_subparsers(dest="command", required=True)

    pe = sub.add_parser("estimate", help="Estimer les coûts par modèle, vague et budget")
    pe.add_argument("--targets", nargs="+", default=["all"], help="Slugs, noms de vagues ou 'all'")
    pe.add_argument("--model", default="claude-sonnet", choices=list(MODELS))
    pe.add_argument("--budget", type=float, default=30.0, help="Budget disponible en USD")
    pe.set_defaults(func=cmd_estimate)

    pc = sub.add_parser("cartograph", help="Cartographier un ou plusieurs codes depuis le snapshot LEGI")
    pc.add_argument("targets", nargs="+")
    pc.set_defaults(func=cmd_cartograph)

    pr = sub.add_parser("run", help="Classification temps réel (calibration / tests ciblés)")
    pr.add_argument("targets", nargs="+")
    pr.add_argument("--model", default="claude-haiku", choices=list(MODELS))
    pr.add_argument("--max-budget-usd", type=float, default=None)
    pr.add_argument("--limit", type=int, default=None)
    pr.add_argument("--pass-num", type=int, default=1)
    pr.add_argument("--workers", type=int, default=1, help="Appels parallèles (ex: 12 pour Mistral)")
    pr.set_defaults(func=cmd_run)

    ps = sub.add_parser("submit-batch", help="Soumettre un job Batch API (-50% + Prompt Caching)")
    ps.add_argument("targets", nargs="+")
    ps.add_argument("--model", default="claude-haiku", choices=list(MODELS))
    ps.add_argument("--max-budget-usd", type=float, default=None)
    ps.add_argument("--limit", type=int, default=None)
    ps.add_argument("--pass-num", type=int, default=1)
    ps.add_argument("--dry-run", action="store_true")
    ps.set_defaults(func=cmd_submit_batch)

    pb = sub.add_parser("batches", help="Lister les jobs Batch API")
    pb.add_argument("--pending", action="store_true")
    pb.set_defaults(func=cmd_batches)

    pcol = sub.add_parser("collect", help="Collecter les résultats des jobs Batch API terminés")
    pcol.add_argument("--batch-id", default=None)
    pcol.set_defaults(func=cmd_collect)

    pesc = sub.add_parser("escalate", help="Soumettre la Passe 2 (modèle frontier) sur les cas clés de la Passe 1")
    pesc.add_argument("--model", default="claude-sonnet", choices=list(MODELS))
    pesc.add_argument("--max-budget-usd", type=float, default=24.0)
    pesc.add_argument("--confidence-threshold", type=int, default=78)
    pesc.add_argument("--priority", nargs="*", default=None, help="Codes ou vagues prioritaires")
    pesc.add_argument("--dry-run", action="store_true")
    pesc.set_defaults(func=cmd_escalate)

    pst = sub.add_parser("status", help="Afficher l'avancement global et le coût cumulé")
    pst.set_defaults(func=cmd_status)

    pdiff = sub.add_parser("compare-v1", help="Comparer v2 vs baseline v1 (Mistral Small 4)")
    pdiff.add_argument("--code", default=None)
    pdiff.set_defaults(func=cmd_compare_v1)

    prep = sub.add_parser("report", help="Générer CSV, Dashboard HTML interactif et/ou PDF")
    prep.add_argument("--code", default=None)
    prep.add_argument("--csv", action="store_true")
    prep.add_argument("--html", action="store_true")
    prep.add_argument("--pdf", action="store_true")
    prep.set_defaults(func=cmd_report)

    ppub = sub.add_parser("publish", help="Générer data/, analyses/, docs/index.html et README.md pour GitHub")
    ppub.set_defaults(func=cmd_publish)

    preq = sub.add_parser("requalify", help="Auditer et requalifier les décrets d'application (art. 21) vs autonomes (art. 37)")
    preq.add_argument("--code", default=None)
    preq.set_defaults(func=cmd_requalify)

    pj = sub.add_parser("review-juri", help="Passe 2 chirurgicale sur les sections en tension avec la jurisprudence")
    pj.add_argument("--model", default="mistral-large", choices=list(MODELS))
    pj.add_argument("--max-budget-usd", type=float, default=0.60)
    pj.add_argument("--limit", type=int, default=None)
    pj.add_argument("--workers", type=int, default=10)
    pj.add_argument("--codes", nargs="*", default=None)
    pj.add_argument("--dry-run", action="store_true")
    pj.set_defaults(func=cmd_review_juri)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
