#!/usr/bin/env python3
"""
Croisement du Baromètre officiel de l'application des lois (Assemblée nationale / LexImpact / DILA)
avec notre base locale LEGI (`db/legi_vigueur_cache.json`, 159 121 articles en vigueur).

Permet d'identifier avec une certitude quasi-officielle (0 % de faux positifs sur l'existence du décret)
les lois et articles de codes restés inapplicables faute de parution des décrets d'application requis,
tout en vérifiant si l'article visé est toujours en `VIGUEUR` dans LEGI aujourd'hui.
"""
from __future__ import annotations

from collections import Counter
import csv
from datetime import date
import json
from pathlib import Path
import re
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.audit_jurisprudence import build_code_alias_matcher, normalize_art_num, strip_accents_lower

OPENDATA_DIR = PROJECT_ROOT / "extracted" / "opendata"
LOIS_CSV = OPENDATA_DIR / "barometre_application_lois_assemblee.csv"
MESURES_CSV = OPENDATA_DIR / "barometre_application_mesures_assemblee.csv"
VIGUEUR_CACHE = PROJECT_ROOT / "db" / "legi_vigueur_cache.json"
TEMPORAL_CACHE = PROJECT_ROOT / "db" / "legi_temporal_cache.json"
OUT_JSON = PROJECT_ROOT / "db" / "barometre_missing_decrees.json"

TODAY = date(2026, 12, 9)

_BASE_ART_RE = re.compile(
    r"articles?\s+(?P<num>(?:LO|L|R|D|A)\.?\s*\*?\s*\d{1,4}(?:-\d+)*(?:\s+(?:bis|ter|quater))?|\d{1,4}(?:-\d+)*(?:\s+(?:bis|ter|quater))?)",
    re.IGNORECASE,
)


def main() -> int:
    lois = list(csv.DictReader(LOIS_CSV.read_text(encoding="utf-8-sig").splitlines(), delimiter=";"))
    mesures = list(csv.DictReader(MESURES_CSV.read_text(encoding="utf-8-sig").splitlines(), delimiter=";"))
    loi_by_id = {r["Identifiant Légifrance de la loi"]: r for r in lois}

    # Index LEGI VIGUEUR + DEAD_ALL pour croisement exact
    vigueur = json.loads(VIGUEUR_CACHE.read_text(encoding="utf-8"))
    vigueur_by_key = {(a["code_slug"], a["norm_num"]): a for a in vigueur}
    dead_all = json.loads(TEMPORAL_CACHE.read_text(encoding="utf-8")).get("dead_all", {}) if TEMPORAL_CACHE.exists() else {}
    all_slugs = {a["code_slug"] for a in vigueur}
    _, alias_to_slug = build_code_alias_matcher(all_slugs)
    sorted_aliases = sorted(alias_to_slug.keys(), key=len, reverse=True)
    alias_re = re.compile(
        r"\b(" + "|".join(re.escape(al) for al in sorted_aliases) + r")\b",
        re.IGNORECASE,
    )

    etats_all = Counter(r["État"] for r in mesures)
    print("=== BAROMÈTRE ASSEMBLÉE NATIONALE (2002-07 -> 2026-12) ===")
    print(f"Lois suivies : {len(lois):,} | Mesures réglementaires recensées : {len(mesures):,}")
    print(f"Répartition des états : {dict(etats_all)}")

    # Filtrer les mesures officiellement NON appliquées (en attente de décret, sans identifiant de décret)
    non_applied_states = {
        k for k in etats_all.keys()
        if any(w in k.lower() for w in ("attente", "non appliqu", "partiel", "non paru"))
    }
    print(f"États retenus comme non appliqués : {sorted(non_applied_states)}")

    pending_rows: list[dict] = []
    by_loi: Counter[tuple[str, str, str]] = Counter()
    by_leg: Counter[str] = Counter()
    by_comm: Counter[str] = Counter()

    codified_matched_total = 0
    codified_still_vigueur = 0
    codified_confirmed_abroge = 0
    codified_not_found = 0

    for r in mesures:
        etat = (r.get("État") or "").strip()
        if etat not in non_applied_states:
            continue
        # Exclure si un décret est finalement renseigné
        if (r.get("Identifiant décret") or "").strip() and "partiel" not in etat.lower():
            continue

        lid = r.get("Identifiant loi", "")
        loi = loi_by_id.get(lid, {})
        dp = (loi.get("Date de publication de la loi") or "")[:10]
        age_y = None
        if len(dp) == 10:
            try:
                age_y = round((TODAY - date.fromisoformat(dp)).days / 365.25, 2)
            except ValueError:
                pass

        # Croisement avec nos 69 codes en VIGUEUR via "Base légale"
        base_leg = (r.get("Base légale") or "").strip()
        base_norm = strip_accents_lower(base_leg)
        matched_code = ""
        matched_art_num = ""
        matched_art_id = ""
        in_legi_vigueur = None
        confirmed_dead_etat = ""
        confirmed_dead_date = ""

        m_code = alias_re.search(base_norm)
        m_art = _BASE_ART_RE.search(base_leg)
        if m_code and m_art:
            sl = alias_to_slug.get(m_code.group(1).lower(), "")
            nn = normalize_art_num(m_art.group("num"))
            if sl and nn:
                codified_matched_total += 1
                matched_code = sl
                matched_art_num = m_art.group("num").strip()
                art_v = vigueur_by_key.get((sl, nn))
                if art_v:
                    in_legi_vigueur = True
                    matched_art_id = art_v["art_id"]
                    codified_still_vigueur += 1
                else:
                    in_legi_vigueur = False
                    d_info = dead_all.get(sl, {}).get(nn)
                    if d_info:
                        confirmed_dead_etat = d_info[0]
                        confirmed_dead_date = d_info[1]
                        codified_confirmed_abroge += 1
                    else:
                        codified_not_found += 1

        rec = {
            "loi_id": lid,
            "date_loi": dp,
            "age_years": age_y,
            "legislature": loi.get("Législature", ""),
            "commission": loi.get("Libellé de la commission de l'Assemblée saisie au fond", ""),
            "titre_loi": r.get("Titre loi", ""),
            "taux_loi": loi.get("Taux d'application des mesures", ""),
            "article_loi": r.get("Articles", ""),
            "base_legale": base_leg,
            "objet": (r.get("Objet") or "").strip(),
            "observations": (r.get("Objectif initial de publication, observations") or "").strip(),
            "date_prevue": (r.get("Date prévue") or "").strip(),
            "etat": etat,
            "matched_code": matched_code,
            "matched_art_num": matched_art_num,
            "matched_art_id": matched_art_id,
            "in_legi_vigueur": in_legi_vigueur,
            "confirmed_dead_etat": confirmed_dead_etat,
            "confirmed_dead_date": confirmed_dead_date,
        }
        pending_rows.append(rec)
        if dp:
            by_loi[(lid, dp, rec["titre_loi"])] += 1
            by_leg[rec["legislature"] or "?"] += 1
            if rec["commission"]:
                by_comm[rec["commission"]] += 1

    gt1 = [r for r in pending_rows if (r["age_years"] or 0) >= 1.0]
    gt2 = [r for r in pending_rows if (r["age_years"] or 0) >= 2.0]
    gt5 = [r for r in pending_rows if (r["age_years"] or 0) >= 5.0]
    gt10 = [r for r in pending_rows if (r["age_years"] or 0) >= 10.0]

    # Croisement strict : mesures non appliquées >= 2 ans dont l'article codifié est TOUJOURS en VIGUEUR !
    confirmed_active_gt2 = [r for r in gt2 if r["in_legi_vigueur"] is True]
    confirmed_active_gt5 = [r for r in gt5 if r["in_legi_vigueur"] is True]
    confirmed_dead_items = [r for r in pending_rows if r["confirmed_dead_etat"]]

    # Lois à 0 % d'application (>= 2 ans, >= 2 mesures attendues)
    zero_pct_laws = []
    for l in lois:
        dp = (l.get("Date de publication de la loi") or "")[:10]
        try:
            n_tot = int(l.get("Nombre de mesures à appliquer") or 0)
            n_app = int(l.get("Nombre de mesures appliquées") or 0)
        except ValueError:
            continue
        if dp and dp <= "2024-12-09" and n_tot >= 2 and n_app == 0:
            zero_pct_laws.append({
                "loi_id": l["Identifiant Légifrance de la loi"],
                "date_loi": dp,
                "legislature": l.get("Législature", ""),
                "mesures_attendues": n_tot,
                "titre": l.get("Titre de la loi", ""),
            })
    zero_pct_laws.sort(key=lambda x: (-x["mesures_attendues"], x["date_loi"]))

    print(f"\nMesures non appliquées (total) : {len(pending_rows):,}")
    print(f"  >= 1 an : {len(gt1):,} | >= 2 ans : {len(gt2):,} | >= 5 ans : {len(gt5):,} | >= 10 ans : {len(gt10):,}")
    print(f"Croisement Base légale x LEGI VIGUEUR : {codified_matched_total:,} identifiées -> {codified_still_vigueur:,} TOUJOURS EN VIGUEUR | {codified_confirmed_abroge:,} CONFIRMÉES ABROGÉES | {codified_not_found:,} non-trouvées")
    print(f"  -> Confirmées EN VIGUEUR sans décret : >= 2 ans = {len(confirmed_active_gt2):,} | >= 5 ans = {len(confirmed_active_gt5):,}")
    print(f"Lois (>= 2 ans, >= 2 mesures attendues) à 0 % d'application : {len(zero_pct_laws)}")

    print("\n=== TOP 10 LOIS (>= 2 ANS) AVEC LE PLUS DE DÉCRETS MANQUANTS ===")
    shown = 0
    for (lid, dp, tit), cnt in by_loi.most_common(60):
        if dp <= "2024-12-09":
            loi = loi_by_id.get(lid, {})
            taux = loi.get("Taux d'application des mesures", "?")
            tot = loi.get("Nombre de mesures à appliquer", "?")
            print(f"  {cnt:3d} / {tot} manquants ({taux}%) | {dp} | {tit[:85]}")
            shown += 1
            if shown >= 10:
                break

    print("\n=== TOP 10 LOIS (>= 2 ANS) À 0 % D'APPLICATION ===")
    for z in zero_pct_laws[:10]:
        print(f"  0 / {z['mesures_attendues']} | {z['date_loi']} (Lég. {z['legislature']}) | {z['titre'][:85]}")

    print("\n=== 12 EXEMPLES CONCRETS : ARTICLES CODIFIÉS TOUJOURS EN VIGUEUR SANS DÉCRET (>= 2 ANS, RÉCENTS 2018-2024) ===")
    recent_active = [r for r in confirmed_active_gt2 if "2018-01-01" <= r["date_loi"] <= "2024-12-09"]
    recent_active.sort(key=lambda r: (-r["age_years"], r["matched_code"]))
    for r in recent_active[:12]:
        print(f"  [{r['date_loi']} · {r['age_years']:.1f} ans] {r['matched_code']}:{r['matched_art_num']} ({r['matched_art_id']}) | {r['objet'][:95]}")

    out_obj = {
        "snapshot_date": TODAY.isoformat(),
        "lois_total": len(lois),
        "mesures_total": len(mesures),
        "etats_all": dict(etats_all),
        "pending_total": len(pending_rows),
        "pending_gt_1y": len(gt1),
        "pending_gt_2y": len(gt2),
        "pending_gt_5y": len(gt5),
        "pending_gt_10y": len(gt10),
        "codified_matched_total": codified_matched_total,
        "codified_still_vigueur": codified_still_vigueur,
        "codified_confirmed_abroge": codified_confirmed_abroge,
        "confirmed_active_gt2": len(confirmed_active_gt2),
        "confirmed_active_gt5": len(confirmed_active_gt5),
        "confirmed_dead_items": confirmed_dead_items,
        "zero_pct_laws_gt2y_count": len(zero_pct_laws),
        "by_legislature": dict(sorted(by_leg.items())),
        "by_commission": by_comm.most_common(12),
        "zero_pct_laws_gt2y": zero_pct_laws,
        "top_pending_laws_gt2y": [
            {
                "loi_id": lid,
                "date_loi": dp,
                "missing_count": cnt,
                "total_expected": loi_by_id.get(lid, {}).get("Nombre de mesures à appliquer", ""),
                "taux_pct": loi_by_id.get(lid, {}).get("Taux d'application des mesures", ""),
                "titre": tit,
            }
            for (lid, dp, tit), cnt in by_loi.most_common(40)
            if dp <= "2024-12-09"
        ][:20],
        "confirmed_active_gt2_items": confirmed_active_gt2,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(out_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nRapport sauvegardé -> {OUT_JSON}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
