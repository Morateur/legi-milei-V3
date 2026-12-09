#!/usr/bin/env python3
"""
Audit Open Data des Textes Non Codifiés en vigueur (`TNC_en_vigueur`)
présents dans l'archive locale officielle `Freemium_legi_global_*.tar.gz` (0 €, 0 téléchargement).

Couvre les grandes lois et décrets hors codes (loi 1881 presse, 1901 associations, 1905 laïcité,
1965 copropriété, 1978 Informatique & Libertés, 1986 audiovisuel, 1989 baux d'habitation,
décrets autonomes et arrêtés en vigueur) :
  1. Renvois explicites cassés d'un texte TNC `VIGUEUR` vers un article `ABROGÉ / PÉRIMÉ / TRANSFÉRÉ`
     de l'un des 69 codes officiels (hors contextes historiques).
  2. Cartographie des citations actives `TNC -> 69 codes` (centralité hors codes).
  3. Institutions officiellement supprimées encore citées dans des TNC en vigueur (TGI, DIRECCTE, RSI, CSA...).
  4. Montants encore exprimés en francs français dans des TNC en vigueur.
  5. Coquilles mécaniques (`de de`, `la la`, `et et`...) et guillemets déséquilibrés.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import html
import json
from pathlib import Path
import re
import sys
import tarfile
import time
import xml.etree.ElementTree as ET

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.codes import CODES
from scripts.audit_jurisprudence import build_code_alias_matcher, normalize_art_num, strip_accents_lower
from scripts.legi_linter import (
    DEFUNCT_INSTITUTIONS,
    _DUP_WORD_RE,
    _FRANCS_EXCLUDE_RE,
    _FRANCS_RE,
    _HISTORICAL_CTX_RE,
    _TAG_RE,
    _extract_candidate_nums_raw,
)

DEFAULT_TAR = PROJECT_ROOT / "extracted" / "Freemium_legi_global_20261108-140000.tar.gz"
VIGUEUR_CACHE = PROJECT_ROOT / "db" / "legi_vigueur_cache.json"
TEMPORAL_CACHE = PROJECT_ROOT / "db" / "legi_temporal_cache.json"
OUT_JSON = PROJECT_ROOT / "db" / "legi_tnc_audit.json"
OUT_SUMMARY = PROJECT_ROOT / "data" / "tnc_audit_summary.json"

_ETAT_VIGUEUR_BYTES = b"<ETAT>VIGUEUR</ETAT>"

# Exclure les articles purement modificateurs qui ne font que citer des articles de codes pour les modifier/abroger
_MODIFYING_ART_HEAD_RE = re.compile(
    r"^(?:le\s+code|l'article|les\s+articles|au\s+[a-z0-9°]+\s+de\s+l'article|"
    r"apres\s+l'article|il\s+est\s+insere|est\s+abroge|sont\s+abroges|"
    r"l'ordonnance\s+n°|la\s+loi\s+n°|le\s+decret\s+n°)",
    re.IGNORECASE,
)
_MODIFYING_VERBS_RE = re.compile(
    r"\b(?:est\s+ainsi\s+modifie|sont\s+ainsi\s+modifies|est\s+remplace\s+par|"
    r"sont\s+remplaces\s+par|est\s+abroge|sont\s+abroges|est\s+complete\s+par|"
    r"est\s+insere\s+un\s+article|sont\s+inseres\s+les\s+articles|"
    r"sont\s+supprimes|est\s+supprime|"
    r"les\s+mots\s*:?\s*[«\"].{1,80}?sont\s+(?:remplaces|supprimes))\b",
    re.IGNORECASE,
)

# Contexte historique propre aux TNC (mentions rétrospectives d'institutions réformées)
_TNC_HIST_INST_RE = re.compile(
    r"\b(?:ancien\s+regime\s+social\s+des\s+independants|"
    r"transformation\s+de\s+pole\s+emploi\s+en\s+france\s+travail|"
    r"ex-?rsi|ex-?csa|ex-?anpe|anciennement\s+denomme|"
    r"succed(?:e|ant)\s+(?:au|a\s+l))\b",
    re.IGNORECASE,
)

# Français grammaticalement valide : "en en délibérant", "en en informant"...
_EN_EN_VALID_RE = re.compile(
    r"\ben\s+en\s+[a-zàâéèêëîïôùûüç'-]{3,}ant\b",
    re.IGNORECASE,
)

# Loi budgétaire annuelle (LFI / LFSS) — souvent restée VIGUEUR dans LEGI après clôture d'exercice
_ANNUAL_BUDGET_RE = re.compile(
    r"\bloi\b.{0,45}\b(?:de\s+finances|de\s+financement\s+de\s+la\s+securite\s+sociale)\b",
    re.IGNORECASE,
)

# Suffixes latins ou lettres capitales CGI qui prolongent un numéro d'article (ex. 1609 C, 44 terdecies)
_TRAILING_ART_CONT_RE = re.compile(r"^(?:decies|cies|\s+[A-Z]{1,2}(?=\b|[\s,\.;:\)]))")


def _parse_text(root: ET.Element) -> str:
    cont_el = root.find(".//BLOC_TEXTUEL/CONTENU")
    if cont_el is None:
        return ""
    raw_inner = ET.tostring(cont_el, encoding="unicode")
    chunks = re.split(r"</p>|<br\s*/?>", raw_inner, flags=re.IGNORECASE)
    parts = [" ".join(html.unescape(_TAG_RE.sub(" ", c)).split()) for c in chunks]
    return " ".join(p for p in parts if p)


def scan_tnc_tar(tar_path: Path = DEFAULT_TAR) -> dict:
    t0 = time.time()
    print("[TNC] Chargement des index 69 codes (VIGUEUR + DEAD)...", flush=True)
    vigueur = json.loads(VIGUEUR_CACHE.read_text(encoding="utf-8"))
    alive_nums: dict[str, set[str]] = defaultdict(set)
    for a in vigueur:
        alive_nums[a["code_slug"]].add(a["norm_num"])

    tcache = json.loads(TEMPORAL_CACHE.read_text(encoding="utf-8"))
    dead_all: dict[str, dict[str, list[str]]] = tcache.get("dead_all", {})
    # Ajouter aussi VIGUEUR_DIFF dans alive_nums pour ne pas marquer un futur article comme mort
    for a in tcache.get("vigueur_diff", []):
        alive_nums[a["code_slug"]].add(a["norm_num"])

    all_slugs = set(CODES.keys())
    (forward_pat, reverse_pat, code_tail_pat), alias_to_slug = build_code_alias_matcher(all_slugs)
    prefixed_codes = {
        sl for sl, nums in alive_nums.items()
        if nums and sum(1 for x in nums if re.match(r"^(?:LO|L|R|D|A)\d", x)) / len(nums) > 0.70
    }

    tnc_xml_seen = 0
    tnc_vigueur_articles = 0
    tnc_vigueur_substantive = 0
    tnc_distinct_texts: set[str] = set()
    by_nature: Counter[str] = Counter()

    # Citations actives TNC -> 69 codes
    active_cites_by_code: Counter[str] = Counter()
    active_cites_total = 0

    # Anomalies détectées dans les TNC en vigueur
    dangling_to_code: list[dict] = []
    seen_dangling: set[tuple[str, str, str]] = set()
    defunct_insts: list[dict] = []
    francs_hits: list[dict] = []
    dup_words: list[dict] = []
    unbalanced_guill: list[dict] = []

    print(f"[TNC] Passe streaming sur {tar_path.name} (cible : TNC_en_vigueur)...", flush=True)
    with tarfile.open(tar_path, "r|gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = member.name
            if not (name.endswith(".xml") and "LEGIARTI" in name and "/TNC_en_vigueur/" in name):
                continue
            f = tar.extractfile(member)
            if f is None:
                continue
            raw = f.read()
            tnc_xml_seen += 1
            if tnc_xml_seen % 250_000 == 0:
                print(
                    f"  [TNC] {tnc_xml_seen:,} XML TNC lus | {tnc_vigueur_articles:,} VIGUEUR "
                    f"({len(tnc_distinct_texts):,} textes) | {len(dangling_to_code):,} renvois morts -> codes "
                    f"— {time.time() - t0:.1f}s",
                    flush=True,
                )

            if _ETAT_VIGUEUR_BYTES not in raw:
                continue

            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                continue

            tnc_vigueur_articles += 1
            texte_el = root.find(".//CONTEXTE/TEXTE")
            if texte_el is None:
                continue
            text_cid = (texte_el.attrib.get("cid") or "").strip()
            text_nature = (texte_el.attrib.get("nature") or "AUTRE").strip().upper()
            text_num = (texte_el.attrib.get("num") or "").strip()
            text_date = (texte_el.attrib.get("date_signature") or texte_el.attrib.get("date_publi") or "").strip()
            titre_el = texte_el.find("TITRE_TXT")
            text_titre = " ".join(((titre_el.text if titre_el is not None else "") or "").split())[:180]

            if text_cid:
                tnc_distinct_texts.add(text_cid)
            by_nature[text_nature] += 1

            art_id = (root.findtext(".//META_COMMUN/ID") or "").strip()
            art_num = (root.findtext(".//META_ARTICLE/NUM") or "").strip()
            date_debut = (root.findtext(".//META_ARTICLE/DATE_DEBUT") or "").strip()

            txt = _parse_text(root)
            if not txt or len(txt) < 25:
                continue
            norm = strip_accents_lower(txt)

            # Exclure les articles purement modificateurs ("L'article L. X est ainsi modifié : ...")
            if _MODIFYING_VERBS_RE.search(norm[:320]) or (
                _MODIFYING_ART_HEAD_RE.match(norm[:120]) and "modifi" in norm[:260]
            ):
                continue

            tnc_vigueur_substantive += 1

            # 1. Renvois explicites vers les 69 codes (actifs + cassés)
            if "code" in norm and "article" in norm:
                def _check_code_ref(tgt_slug: str, raw_c: str, norm_c: str, s0: int, e0: int) -> None:
                    nonlocal active_cites_total
                    if not norm_c or tgt_slug not in alive_nums:
                        return
                    if tgt_slug in prefixed_codes and not re.match(r"^(?:LO|L|R|D|A)\d", norm_c):
                        return
                    # Garde-fou CGI / suffixes latins : si raw_c est tronqué avant une lettre capitale (1609 C)
                    # ou avant "decies" (44 ter -> 44 terdecies), vérifier le numéro complet !
                    raw_win = txt[max(0, s0) : min(len(txt), e0 + 25)]
                    mr = re.search(re.escape(raw_c), raw_win, re.IGNORECASE)
                    if mr:
                        after_raw = raw_win[mr.end() : mr.end() + 14]
                        mc = _TRAILING_ART_CONT_RE.match(after_raw)
                        if mc:
                            full_raw = (raw_c + mc.group(0)).strip()
                            full_norm = normalize_art_num(full_raw)
                            if full_norm in alive_nums[tgt_slug]:
                                active_cites_total += 1
                                active_cites_by_code[tgt_slug] += 1
                                return
                            # Ne jamais marquer le préfixe tronqué comme mort ; vérifier le numéro complet
                            raw_c, norm_c = full_raw, full_norm
                    if norm_c in alive_nums[tgt_slug]:
                        active_cites_total += 1
                        active_cites_by_code[tgt_slug] += 1
                        return
                    # Vérifier variantes partielles
                    if " " in raw_c:
                        toks = raw_c.split()
                        for k in range(len(toks) - 1, 0, -1):
                            if normalize_art_num(" ".join(toks[:k])) in alive_nums[tgt_slug]:
                                active_cites_total += 1
                                active_cites_by_code[tgt_slug] += 1
                                return
                    ctx = norm[max(0, s0 - 80) : min(len(norm), e0 + 120)]
                    if _HISTORICAL_CTX_RE.search(ctx) or _MODIFYING_VERBS_RE.search(ctx):
                        return
                    dead_info = dead_all.get(tgt_slug, {}).get(norm_c)
                    if not dead_info:
                        return
                    dk = (art_id, tgt_slug, norm_c)
                    if dk in seen_dangling:
                        return
                    seen_dangling.add(dk)
                    dangling_to_code.append({
                        "tnc_cid": text_cid,
                        "tnc_nature": text_nature,
                        "tnc_num": text_num,
                        "tnc_date": text_date,
                        "tnc_titre": text_titre,
                        "art_id": art_id,
                        "art_num": art_num,
                        "date_debut": date_debut,
                        "tgt_code": tgt_slug,
                        "tgt_code_label": CODES.get(tgt_slug, {}).get("titre", tgt_slug),
                        "tgt_art_num": raw_c,
                        "tgt_norm": norm_c,
                        "tgt_etat": dead_info[0],
                        "tgt_date_fin": dead_info[1],
                        "snippet": txt[max(0, s0 - 45) : min(len(txt), e0 + 95)].strip(),
                    })

                for m in forward_pat.finditer(norm):
                    tgt = alias_to_slug.get(m.group("f_code"))
                    if tgt:
                        for rc, nc in _extract_candidate_nums_raw(m.group("f_arts")):
                            _check_code_ref(tgt, rc, nc, m.start(), m.end())

                if "notamment" in norm:
                    for m in reverse_pat.finditer(norm):
                        pref = norm[max(0, m.start() - 120) : m.start()]
                        cm = code_tail_pat.search(pref)
                        if cm:
                            tgt = alias_to_slug.get(cm.group("r_code"))
                            if tgt:
                                for rc, nc in _extract_candidate_nums_raw(m.group("r_arts")):
                                    _check_code_ref(tgt, rc, nc, m.start(), m.end())

            # 2. Institutions officiellement supprimées (sur LOI / ORDONNANCE / DECRET / ARRETE)
            for inst_key, inst_label, inst_pat in DEFUNCT_INSTITUTIONS:
                mi = inst_pat.search(norm)
                if mi:
                    ctx_i = norm[max(0, mi.start() - 80) : min(len(norm), mi.end() + 80)]
                    if not _HISTORICAL_CTX_RE.search(ctx_i) and not _TNC_HIST_INST_RE.search(ctx_i):
                        defunct_insts.append({
                            "tnc_cid": text_cid,
                            "tnc_nature": text_nature,
                            "tnc_num": text_num,
                            "tnc_date": text_date,
                            "tnc_titre": text_titre,
                            "art_id": art_id,
                            "art_num": art_num,
                            "institution_key": inst_key,
                            "institution_label": inst_label,
                            "snippet": txt[max(0, mi.start() - 45) : min(len(txt), mi.end() + 85)].strip(),
                        })
                        break

            # 3. Montants encore en francs (distinguer textes pérennes vs lois budgétaires annuelles LFI/LFSS)
            if "franc" in norm:
                mf = _FRANCS_RE.search(norm)
                if mf:
                    ctx_f = norm[max(0, mf.start() - 80) : min(len(norm), mf.end() + 90)]
                    if not _FRANCS_EXCLUDE_RE.search(ctx_f) and not _HISTORICAL_CTX_RE.search(ctx_f):
                        is_annual_budget = bool(_ANNUAL_BUDGET_RE.search(strip_accents_lower(text_titre)))
                        francs_hits.append({
                            "tnc_cid": text_cid,
                            "tnc_nature": text_nature,
                            "tnc_num": text_num,
                            "tnc_date": text_date,
                            "tnc_titre": text_titre,
                            "art_id": art_id,
                            "art_num": art_num,
                            "is_annual_budget": is_annual_budget,
                            "match": txt[mf.start() : mf.end()].strip(),
                            "snippet": txt[max(0, mf.start() - 45) : min(len(txt), mf.end() + 85)].strip(),
                        })

            # 4. Coquilles mécaniques (mots doublés & guillemets) sur LOI / ORDONNANCE / DECRET
            if text_nature in ("LOI", "LOI_ORGANIQUE", "ORDONNANCE", "DECRET"):
                md = _DUP_WORD_RE.search(txt)
                if md:
                    ctx_d = txt[max(0, md.start() - 45) : min(len(txt), md.end() + 55)]
                    is_valid_en_en = md.group(0).lower() == "en en" and bool(_EN_EN_VALID_RE.search(ctx_d))
                    if not is_valid_en_en and not re.search(r"«[^»]*»|\"[^\"]*\"", ctx_d):
                        dup_words.append({
                            "tnc_cid": text_cid,
                            "tnc_nature": text_nature,
                            "tnc_titre": text_titre,
                            "art_id": art_id,
                            "art_num": art_num,
                            "match": md.group(0),
                            "snippet": ctx_d.strip(),
                        })
                n_o = txt.count("«")
                n_c = txt.count("»")
                # En typographie juridique française, « peut se répéter à chaque alinéa ;
                # seul un excès de guillemets fermants (» > « avec au moins 1 «) signale une vraie rupture.
                if n_c > n_o and n_o >= 1 and (n_o + n_c) <= 12:
                    unbalanced_guill.append({
                        "tnc_cid": text_cid,
                        "tnc_nature": text_nature,
                        "tnc_titre": text_titre,
                        "art_id": art_id,
                        "art_num": art_num,
                        "detail": f"{n_o} « vs {n_c} »",
                        "snippet": txt[:160],
                    })

    # Statistiques détaillées par nature (LOI/ORDONNANCE/DECRET vs ARRETE)
    dangling_by_nature = Counter(x["tnc_nature"] for x in dangling_to_code)
    dangling_by_tgt_code = Counter(x["tgt_code"] for x in dangling_to_code)
    inst_by_key = Counter(x["institution_key"] for x in defunct_insts)
    inst_by_nature = Counter(x["tnc_nature"] for x in defunct_insts)
    francs_by_nature = Counter(x["tnc_nature"] for x in francs_hits)

    summary = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_s": round(time.time() - t0, 1),
        "tnc_xml_scanned": tnc_xml_seen,
        "tnc_vigueur_articles": tnc_vigueur_articles,
        "tnc_vigueur_substantive": tnc_vigueur_substantive,
        "tnc_distinct_texts": len(tnc_distinct_texts),
        "tnc_articles_by_nature": dict(by_nature.most_common(12)),
        "active_tnc_citations_to_69_codes": active_cites_total,
        "top_codes_cited_by_tnc": active_cites_by_code.most_common(15),
        "dangling_tnc_to_code_total": len(dangling_to_code),
        "dangling_tnc_to_code_by_nature": dict(dangling_by_nature.most_common()),
        "top_target_codes_broken_in_tnc": dangling_by_tgt_code.most_common(15),
        "defunct_institutions_total": len(defunct_insts),
        "defunct_institutions_by_nature": dict(inst_by_nature.most_common()),
        "top_defunct_institutions": inst_by_key.most_common(15),
        "francs_total": len(francs_hits),
        "francs_by_nature": dict(francs_by_nature.most_common()),
        "francs_permanent_loi_ord_decret": sum(
            1 for x in francs_hits
            if x["tnc_nature"] in ("LOI", "LOI_ORGANIQUE", "ORDONNANCE", "DECRET") and not x.get("is_annual_budget")
        ),
        "francs_annual_budget_loi": sum(1 for x in francs_hits if x.get("is_annual_budget")),
        "dup_words_loi_ord_decret": len(dup_words),
        "unbalanced_guill_loi_ord_decret": len(unbalanced_guill),
    }

    # Garder les lois/ordonnances/décrets en tête pour les exemples les plus pertinents
    prio_nat = {"LOI": 0, "LOI_ORGANIQUE": 0, "ORDONNANCE": 1, "DECRET": 2}
    dangling_to_code.sort(key=lambda x: (prio_nat.get(x["tnc_nature"], 9), -(int(x["tnc_date"][:4]) if x["tnc_date"][:4].isdigit() else 0)))
    defunct_insts.sort(key=lambda x: (prio_nat.get(x["tnc_nature"], 9), -(int(x["tnc_date"][:4]) if x["tnc_date"][:4].isdigit() else 0)))
    francs_hits.sort(key=lambda x: (1 if x.get("is_annual_budget") else 0, prio_nat.get(x["tnc_nature"], 9), -(int(x["tnc_date"][:4]) if x["tnc_date"][:4].isdigit() else 0)))

    OUT_SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    OUT_SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    full_out = {
        "summary": summary,
        "dangling_to_code_loi_ord_decret": [x for x in dangling_to_code if x["tnc_nature"] in prio_nat][:6500],
        "dangling_to_code_arrete_sample": [x for x in dangling_to_code if x["tnc_nature"] not in prio_nat][:500],
        "defunct_insts_loi_ord_decret_sample": [x for x in defunct_insts if x["tnc_nature"] in prio_nat][:1500],
        "francs_loi_ord_decret_sample": [x for x in francs_hits if x["tnc_nature"] in prio_nat][:1000],
        "dup_words": dup_words[:500],
        "unbalanced_guill": unbalanced_guill[:500],
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(full_out, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n================ AUDIT TNC_EN_VIGUEUR (0 €, LOCAL) ================")
    print(f"  XML TNC lus / Articles VIGUEUR / Substantiels : {tnc_xml_seen:,} / {tnc_vigueur_articles:,} / {tnc_vigueur_substantive:,}")
    print(f"  Textes TNC distincts en vigueur               : {len(tnc_distinct_texts):,}")
    print(f"  Citations actives TNC -> 69 codes             : {active_cites_total:,}")
    print(f"  Renvois cassés TNC -> 69 codes abrogés        : {len(dangling_to_code):,} {dict(dangling_by_nature.most_common(5))}")
    print(f"  Institutions supprimées dans TNC VIGUEUR      : {len(defunct_insts):,} {dict(inst_by_nature.most_common(5))}")
    print(f"  Montants encore en francs dans TNC VIGUEUR    : {len(francs_hits):,} {dict(francs_by_nature.most_common(5))}")
    print(f"  Coquilles (LOI/ORD/DECRET) : mots doublés={len(dup_words):,} | guillemets={len(unbalanced_guill):,}")
    print(f"  Temps : {time.time() - t0:.1f}s -> {OUT_SUMMARY}")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit Open Data TNC_en_vigueur (LEGI DILA local, 0 €).")
    parser.add_argument("--tar", type=Path, default=DEFAULT_TAR)
    args = parser.parse_args()
    scan_tnc_tar(args.tar)
    return 0


if __name__ == "__main__":
    sys.exit(main())
