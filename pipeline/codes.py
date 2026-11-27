"""
Registre des codes LEGI et résolution des cibles (slugs, vagues, 'all').
"""
from __future__ import annotations
import csv
from pathlib import Path

from .config import INVENTORY_DIR, V1_BASELINE_DIR, WAVES

# Mapping complet repris de la v1 (69 codes actifs + 2 sans contenu utile)
_RAW_CODES: list[tuple[str, str, str]] = [
    ("code_defense", "LEGITEXT000006071307", "Code de la défense"),
    ("code_environnement", "LEGITEXT000006074220", "Code de l'environnement"),
    ("code_travail", "LEGITEXT000006072050", "Code du travail"),
    ("code_impots", "LEGITEXT000006069577", "Code général des impôts"),
    ("code_civil", "LEGITEXT000006070721", "Code civil"),
    ("code_penal", "LEGITEXT000006070719", "Code pénal"),
    ("code_proc_pen", "LEGITEXT000006071154", "Code de procédure pénale"),
    ("code_proc_civ", "LEGITEXT000006070716", "Code de procédure civile"),
    ("code_commerce", "LEGITEXT000005634379", "Code de commerce"),
    ("code_monetaire", "LEGITEXT000006072026", "Code monétaire et financier"),
    ("code_consommation", "LEGITEXT000006069565", "Code de la consommation"),
    ("code_propriete_intel", "LEGITEXT000006069414", "Code de la propriété intellectuelle"),
    ("code_sante_publique", "LEGITEXT000006072665", "Code de la santé publique"),
    ("code_secu_sociale", "LEGITEXT000006073189", "Code de la sécurité sociale"),
    ("code_rural", "LEGITEXT000006071367", "Code rural et de la pêche maritime"),
    ("code_cgct", "LEGITEXT000006070633", "Code général des collectivités territoriales"),
    ("code_transports", "LEGITEXT000023086525", "Code des transports"),
    ("code_construction", "LEGITEXT000006074096", "Code de la construction et de l'habitation"),
    ("code_urbanisme", "LEGITEXT000006074075", "Code de l'urbanisme"),
    ("code_education", "LEGITEXT000006071191", "Code de l'éducation"),
    ("code_assurances", "LEGITEXT000006073984", "Code des assurances"),
    ("code_action_sociale", "LEGITEXT000006074069", "Code de l'action sociale et des familles"),
    ("code_energie", "LEGITEXT000023983208", "Code de l'énergie"),
    ("code_pensions_civ_mil", "LEGITEXT000006070302", "Code des pensions civiles et militaires de retraite"),
    ("code_commande_publique", "LEGITEXT000037701019", "Code de la commande publique"),
    ("code_fonction_publique", "LEGITEXT000044416551", "Code général de la fonction publique"),
    ("code_securite_interieure", "LEGITEXT000025503132", "Code de la sécurité intérieure"),
    ("code_douanes", "LEGITEXT000006071570", "Code des douanes"),
    ("code_ceseda", "LEGITEXT000006070158", "Code de l'entrée et du séjour des étrangers et du droit d'asile"),
    ("code_route", "LEGITEXT000006074228", "Code de la route"),
    ("code_minier_nouveau", "LEGITEXT000023501962", "Code minier (nouveau)"),
    ("code_forestier_nouveau", "LEGITEXT000025244092", "Code forestier (nouveau)"),
    ("code_justice_admin", "LEGITEXT000006070933", "Code de justice administrative"),
    ("code_org_judiciaire", "LEGITEXT000006071164", "Code de l'organisation judiciaire"),
    ("code_juridictions_fin", "LEGITEXT000006070249", "Code des juridictions financières"),
    ("code_penitentiaire", "LEGITEXT000045476241", "Code pénitentiaire"),
    ("code_justice_pen_mineurs", "LEGITEXT000039086952", "Code de la justice pénale des mineurs"),
    ("code_justice_militaire", "LEGITEXT000006071360", "Code de justice militaire (nouveau)"),
    ("livre_proc_fiscales", "LEGITEXT000006069583", "Livre des procédures fiscales"),
    ("code_impositions_biens_services", "LEGITEXT000044595989", "Code des impositions sur les biens et services"),
    ("cgi_annexe_1", "LEGITEXT000006069568", "Code général des impôts, annexe I"),
    ("cgi_annexe_2", "LEGITEXT000006069569", "Code général des impôts, annexe II"),
    ("cgi_annexe_3", "LEGITEXT000006069574", "Code général des impôts, annexe III"),
    ("cgi_annexe_4", "LEGITEXT000006069576", "Code général des impôts, annexe IV"),
    ("code_deontologie_archi", "LEGITEXT000006074232", "Code de déontologie des architectes"),
    ("code_artisanat", "LEGITEXT000006075116", "Code de l'artisanat"),
    ("code_aviation_civile", "LEGITEXT000006074234", "Code de l'aviation civile"),
    ("code_expropriation", "LEGITEXT000006074224", "Code de l'expropriation pour cause d'utilité publique"),
    ("code_legion_honneur", "LEGITEXT000006071007", "Code de la légion d'honneur et de la médaille militaire"),
    ("code_mutualite", "LEGITEXT000006074067", "Code de la mutualité"),
    ("code_recherche", "LEGITEXT000006071190", "Code de la recherche"),
    ("code_voirie_routiere", "LEGITEXT000006070667", "Code de la voirie routière"),
    ("code_communes_nc", "LEGITEXT000006070300", "Code des communes de la Nouvelle-Calédonie"),
    ("code_douanes_mayotte", "LEGITEXT000006071645", "Code des douanes de Mayotte"),
    ("code_instruments_mon", "LEGITEXT000006070666", "Code des instruments monétaires et des médailles"),
    ("code_pensions_marins", "LEGITEXT000006074066", "Code des pensions de retraite des marins français du commerce, de pêche ou de plaisance"),
    ("code_pensions_mil_inv", "LEGITEXT000006074068", "Code des pensions militaires d'invalidité et des victimes de la guerre"),
    ("code_postes", "LEGITEXT000006070987", "Code des postes et des communications électroniques"),
    ("code_proc_civ_exec", "LEGITEXT000025024948", "Code des procédures civiles d'exécution"),
    ("code_crpa", "LEGITEXT000031366350", "Code des relations entre le public et l'administration"),
    ("code_marine_marchande", "LEGITEXT000006071188", "Code disciplinaire et pénal de la marine marchande"),
    ("code_cinema", "LEGITEXT000020908868", "Code du cinéma et de l'image animée"),
    ("code_domaine_mayotte", "LEGITEXT000006074235", "Code du domaine de l'Etat et des collectivités publiques applicable à la collectivité territoriale de Mayotte"),
    ("code_domaine_fluvial", "LEGITEXT000006074237", "Code du domaine public fluvial et de la navigation intérieure"),
    ("code_patrimoine", "LEGITEXT000006074236", "Code du patrimoine"),
    ("code_service_national", "LEGITEXT000006071335", "Code du service national"),
    ("code_sport", "LEGITEXT000006071318", "Code du sport"),
    ("code_tourisme", "LEGITEXT000006074073", "Code du tourisme"),
    ("code_cgppp", "LEGITEXT000006070299", "Code général de la propriété des personnes publiques"),
    ("code_electoral", "LEGITEXT000006070239", "Code électoral"),
]

CODES: dict[str, dict] = {
    slug: {
        "slug": slug,
        "legitext_id": lid,
        "titre": titre,
        "leaves_csv": INVENTORY_DIR / f"leaf_sections_{slug}.csv",
    }
    for slug, lid, titre in _RAW_CODES
}


def active_slugs() -> list[str]:
    """Retourne les 69 codes classifiés en v1 (ordre des vagues)."""
    seen: list[str] = []
    for wave in WAVES.values():
        for s in wave["slugs"]:
            if s in CODES and s not in seen:
                seen.append(s)
    return seen


def resolve_targets(targets: list[str]) -> list[str]:
    """Résout une liste contenant des slugs, noms de vagues ('vague1_coeur') ou 'all'."""
    out: list[str] = []
    for t in targets:
        if t == "all":
            for s in active_slugs():
                if s not in out:
                    out.append(s)
        elif t in WAVES:
            for s in WAVES[t]["slugs"]:
                if s not in out:
                    out.append(s)
        elif t in CODES:
            if t not in out:
                out.append(t)
        else:
            raise ValueError(
                f"Cible inconnue: {t!r}. Utilisez un slug de code, 'all', ou une vague: {', '.join(WAVES)}"
            )
    return out


def load_v1_summary() -> dict[str, dict]:
    """Charge data/v1_baseline/summary-by-code.csv indexé par code_slug."""
    path = V1_BASELINE_DIR / "summary-by-code.csv"
    if not path.exists():
        return {}
    out: dict[str, dict] = {}
    with path.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            out[r["code_slug"]] = {
                "code_slug": r["code_slug"],
                "code_titre": r["code_titre"],
                "sections": int(r["sections"]),
                "articles": int(r["articles"]),
                "indispensable": int(r["indispensable"]),
                "facultatif": int(r["facultatif"]),
                "a_supprimer": int(r["a_supprimer"]),
                "pct_indispensable": float(r["pct_indispensable"]),
                "pct_facultatif": float(r["pct_facultatif"]),
                "pct_a_supprimer": float(r["pct_a_supprimer"]),
                "tokens_in": int(r["tokens_in"]),
                "tokens_out": int(r["tokens_out"]),
            }
    return out


def load_leaf_rows(slug: str) -> list[dict]:
    """Charge les sections-feuilles cartographiées d'un code."""
    csv_path: Path = CODES[slug]["leaves_csv"]
    if not csv_path.exists():
        raise FileNotFoundError(
            f"Inventaire manquant pour {slug}: {csv_path}. Lancez d'abord: python legi_milei.py cartograph {slug}"
        )
    rows: list[dict] = []
    seen: set[str] = set()
    with csv_path.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            sid = r["id"]
            if sid in seen:
                continue
            seen.add(sid)
            rows.append({
                "id": sid,
                "depth": int(r["depth"]),
                "nb_articles": int(r["nb_articles"]),
                "path": r["path"],
                "title": r["title"],
                "code_slug": slug,
            })
    return sorted(rows, key=lambda x: (x["path"], x["id"]))
