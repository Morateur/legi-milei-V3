#!/usr/bin/env python3
"""
Audit Open Data des Conventions Collectives Nationales (`KALI` — IDCC)
à partir de l'archive officielle `Freemium_kali_global_*.tar.gz` (0 €, local) :
  1. Renvois explicites cassés d'un article de convention collective en vigueur (`VIGUEUR_ETEN` / `VIGUEUR_NON_ETEN`)
     vers un article `ABROGÉ / PÉRIMÉ / TRANSFÉRÉ` des 69 codes (notamment Code du travail 2008 & CSS).
  2. Citations actives `KALI -> 69 codes`.
  3. Institutions supprimées encore citées dans les conventions collectives en vigueur (ANPE, ASSEDIC, DIRECCTE, TGI, RSI, Pôle emploi...).
  4. Montants encore exprimés en francs dans des conventions collectives en vigueur.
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
from scripts.audit_tnc_legi import _TNC_HIST_INST_RE, _TRAILING_ART_CONT_RE, _MODIFYING_VERBS_RE
from scripts.legi_linter import (
    DEFUNCT_INSTITUTIONS,
    _FRANCS_EXCLUDE_RE,
    _FRANCS_RE,
    _HISTORICAL_CTX_RE,
    _TAG_RE,
    _extract_candidate_nums_raw,
)

DEFAULT_TAR = PROJECT_ROOT / "extracted" / "opendata" / "Freemium_kali_global_20261108-140000.tar.gz"
VIGUEUR_CACHE = PROJECT_ROOT / "db" / "legi_vigueur_cache.json"
TEMPORAL_CACHE = PROJECT_ROOT / "db" / "legi_temporal_cache.json"
OUT_JSON = PROJECT_ROOT / "db" / "kali_audit.json"
OUT_SUMMARY = PROJECT_ROOT / "data" / "kali_audit_summary.json"

_VALID_KALI_ETATS = {"VIGUEUR", "VIGUEUR_ETEN", "VIGUEUR_NON_ETEN"}


def _parse_text(root: ET.Element) -> str:
    cont_el = root.find(".//BLOC_TEXTUEL/CONTENU")
    if cont_el is None:
        return ""
    raw_inner = ET.tostring(cont_el, encoding="unicode")
    chunks = re.split(r"</p>|<br\s*/?>", raw_inner, flags=re.IGNORECASE)
    parts = [" ".join(html.unescape(_TAG_RE.sub(" ", c)).split()) for c in chunks]
    return " ".join(p for p in parts if p)


def scan_kali_tar(tar_path: Path = DEFAULT_TAR) -> dict:
    t0 = time.time()
    print("[KALI] Chargement des index 69 codes (VIGUEUR + DEAD)...", flush=True)
    vigueur = json.loads(VIGUEUR_CACHE.read_text(encoding="utf-8"))
    alive_nums: dict[str, set[str]] = defaultdict(set)
    for a in vigueur:
        alive_nums[a["code_slug"]].add(a["norm_num"])

    tcache = json.loads(TEMPORAL_CACHE.read_text(encoding="utf-8"))
    dead_all: dict[str, dict[str, list[str]]] = tcache.get("dead_all", {})
    for a in tcache.get("vigueur_diff", []):
        alive_nums[a["code_slug"]].add(a["norm_num"])

    all_slugs = set(CODES.keys())
    (forward_pat, reverse_pat, code_tail_pat), alias_to_slug = build_code_alias_matcher(all_slugs)
    prefixed_codes = {
        sl for sl, nums in alive_nums.items()
        if nums and sum(1 for x in nums if re.match(r"^(?:LO|L|R|D|A)\d", x)) / len(nums) > 0.70
    }

    kali_xml_seen = 0
    kali_vigueur_articles = 0
    kali_vigueur_eten = 0
    distinct_conventions: set[str] = set()
    distinct_idccs: set[str] = set()

    active_cites_total = 0
    active_cites_by_code: Counter[str] = Counter()

    dangling_to_code: list[dict] = []
    seen_dangling: set[tuple[str, str, str]] = set()
    defunct_insts: list[dict] = []
    francs_hits: list[dict] = []

    print(f"[KALI] Passe streaming sur {tar_path.name}...", flush=True)
    with tarfile.open(tar_path, "r|gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = member.name
            if not (name.endswith(".xml") and "KALIARTI" in name):
                continue
            f = tar.extractfile(member)
            if f is None:
                continue
            raw = f.read()
            kali_xml_seen += 1
            if kali_xml_seen % 100_000 == 0:
                print(
                    f"  [KALI] {kali_xml_seen:,} XML lus | {kali_vigueur_articles:,} VIGUEUR "
                    f"({len(distinct_idccs)} IDCC) | {len(dangling_to_code):,} renvois cassés — {time.time()-t0:.1f}s",
                    flush=True,
                )

            if b"<ETAT>VIGUEUR" not in raw:
                continue

            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                continue

            art_etat = (root.findtext(".//META_ARTICLE/ETAT") or "").strip()
            if art_etat not in _VALID_KALI_ETATS:
                continue

            cont_el = root.find(".//CONTEXTE/CONTENEUR")
            cont_etat = (cont_el.attrib.get("etat") or "").strip() if cont_el is not None else ""
            if cont_etat and cont_etat not in _VALID_KALI_ETATS:
                continue

            cont_cid = (cont_el.attrib.get("cid") or "").strip() if cont_el is not None else ""
            idcc = (cont_el.attrib.get("num") or "").strip() if cont_el is not None else ""
            cont_titre = " ".join(((cont_el.attrib.get("titre") if cont_el is not None else "") or "").split())[:180]

            texte_el = root.find(".//CONTEXTE/TEXTE")
            text_date = (texte_el.attrib.get("date_signature") or "").strip() if texte_el is not None else ""
            titre_el = texte_el.find("TITRE_TXT") if texte_el is not None else None
            text_titre = " ".join(((titre_el.text if titre_el is not None else "") or "").split())[:180]

            kali_vigueur_articles += 1
            if art_etat == "VIGUEUR_ETEN":
                kali_vigueur_eten += 1
            if cont_cid:
                distinct_conventions.add(cont_cid)
            if idcc:
                distinct_idccs.add(idcc)

            art_id = (root.findtext(".//META_COMMUN/ID") or "").strip()
            art_num = (root.findtext(".//META_ARTICLE/NUM") or "").strip()

            txt = _parse_text(root)
            if not txt or len(txt) < 25:
                continue
            norm = strip_accents_lower(txt)

            # 1. Renvois explicites KALI -> 69 codes
            if "code" in norm and "article" in norm:
                def _check_code_ref(tgt_slug: str, raw_c: str, norm_c: str, s0: int, e0: int) -> None:
                    nonlocal active_cites_total
                    if not norm_c or tgt_slug not in alive_nums:
                        return
                    if tgt_slug in prefixed_codes and not re.match(r"^(?:LO|L|R|D|A)\d", norm_c):
                        return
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
                            raw_c, norm_c = full_raw, full_norm
                    if norm_c in alive_nums[tgt_slug]:
                        active_cites_total += 1
                        active_cites_by_code[tgt_slug] += 1
                        return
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
                        "idcc": idcc,
                        "cont_cid": cont_cid,
                        "cont_titre": cont_titre or text_titre,
                        "text_titre": text_titre,
                        "text_date": text_date,
                        "art_id": art_id,
                        "art_num": art_num,
                        "art_etat": art_etat,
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

            # 2. Institutions supprimées (ANPE, ASSEDIC, DIRECCTE, TGI, Pôle emploi...)
            for inst_key, inst_label, inst_pat in DEFUNCT_INSTITUTIONS:
                mi = inst_pat.search(norm)
                if mi:
                    ctx_i = norm[max(0, mi.start() - 80) : min(len(norm), mi.end() + 80)]
                    if not _HISTORICAL_CTX_RE.search(ctx_i) and not _TNC_HIST_INST_RE.search(ctx_i):
                        defunct_insts.append({
                            "idcc": idcc,
                            "cont_cid": cont_cid,
                            "cont_titre": cont_titre or text_titre,
                            "text_date": text_date,
                            "art_id": art_id,
                            "art_num": art_num,
                            "art_etat": art_etat,
                            "institution_key": inst_key,
                            "institution_label": inst_label,
                            "snippet": txt[max(0, mi.start() - 45) : min(len(txt), mi.end() + 85)].strip(),
                        })
                        break

            # 3. Montants en francs encore en vigueur
            if "franc" in norm:
                mf = _FRANCS_RE.search(norm)
                if mf:
                    ctx_f = norm[max(0, mf.start() - 80) : min(len(norm), mf.end() + 90)]
                    if not _FRANCS_EXCLUDE_RE.search(ctx_f) and not _HISTORICAL_CTX_RE.search(ctx_f):
                        francs_hits.append({
                            "idcc": idcc,
                            "cont_cid": cont_cid,
                            "cont_titre": cont_titre or text_titre,
                            "text_date": text_date,
                            "art_id": art_id,
                            "art_num": art_num,
                            "art_etat": art_etat,
                            "match": txt[mf.start() : mf.end()].strip(),
                            "snippet": txt[max(0, mf.start() - 45) : min(len(txt), mf.end() + 85)].strip(),
                        })

    dangling_by_code = Counter(x["tgt_code"] for x in dangling_to_code)
    dangling_by_idcc = Counter(
        f"IDCC {x['idcc']} — {x['cont_titre'][:65]}" if x["idcc"] else x["cont_titre"][:75]
        for x in dangling_to_code
    )
    inst_by_key = Counter(x["institution_key"] for x in defunct_insts)
    eten_dangling = sum(1 for x in dangling_to_code if x["art_etat"] == "VIGUEUR_ETEN")

    summary = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_s": round(time.time() - t0, 1),
        "kali_xml_scanned": kali_xml_seen,
        "kali_vigueur_articles": kali_vigueur_articles,
        "kali_vigueur_eten_articles": kali_vigueur_eten,
        "distinct_conventions": len(distinct_conventions),
        "distinct_idccs": len(distinct_idccs),
        "active_kali_citations_to_69_codes": active_cites_total,
        "top_codes_cited_by_kali": active_cites_by_code.most_common(12),
        "dangling_kali_to_code_total": len(dangling_to_code),
        "dangling_kali_vigueur_eten": eten_dangling,
        "top_target_codes_broken_in_kali": dangling_by_code.most_common(12),
        "top_idccs_with_broken_refs": dangling_by_idcc.most_common(15),
        "defunct_institutions_total": len(defunct_insts),
        "top_defunct_institutions": inst_by_key.most_common(15),
        "francs_total": len(francs_hits),
        "francs_vigueur_eten": sum(1 for x in francs_hits if x["art_etat"] == "VIGUEUR_ETEN"),
    }

    # Prioriser VIGUEUR_ETEN + accords récents
    dangling_to_code.sort(key=lambda x: (0 if x["art_etat"] == "VIGUEUR_ETEN" else 1, -(int(x["text_date"][:4]) if x["text_date"][:4].isdigit() else 0)))
    defunct_insts.sort(key=lambda x: (0 if x["art_etat"] == "VIGUEUR_ETEN" else 1, -(int(x["text_date"][:4]) if x["text_date"][:4].isdigit() else 0)))
    francs_hits.sort(key=lambda x: (0 if x["art_etat"] == "VIGUEUR_ETEN" else 1, -(int(x["text_date"][:4]) if x["text_date"][:4].isdigit() else 0)))

    OUT_SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    OUT_SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(
        json.dumps(
            {
                "summary": summary,
                "dangling_sample": dangling_to_code[:2000],
                "defunct_insts_sample": defunct_insts[:1000],
                "francs_sample": francs_hits[:500],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print("\n================ AUDIT KALI (CONVENTIONS COLLECTIVES, 0 €) ================")
    print(f"  XML KALI lus / Articles VIGUEUR (dont ÉTENDUS) : {kali_xml_seen:,} / {kali_vigueur_articles:,} ({kali_vigueur_eten:,})")
    print(f"  Conventions / IDCC distincts en vigueur        : {len(distinct_conventions):,} / {len(distinct_idccs):,}")
    print(f"  Citations actives KALI -> 69 codes             : {active_cites_total:,}")
    print(f"  Renvois cassés KALI -> 69 codes abrogés        : {len(dangling_to_code):,} (dont {eten_dangling:,} VIGUEUR_ETEN)")
    print(f"  Institutions supprimées dans KALI VIGUEUR      : {len(defunct_insts):,} {dict(inst_by_key.most_common(6))}")
    print(f"  Montants encore en francs dans KALI VIGUEUR    : {len(francs_hits):,}")
    print(f"  Temps : {time.time() - t0:.1f}s -> {OUT_SUMMARY}")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit Open Data KALI (Conventions collectives IDCC, 0 €).")
    parser.add_argument("--tar", type=Path, default=DEFAULT_TAR)
    args = parser.parse_args()
    scan_kali_tar(args.tar)
    return 0


if __name__ == "__main__":
    sys.exit(main())
