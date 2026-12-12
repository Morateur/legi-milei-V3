#!/usr/bin/env python3
"""
Contrôle de la discipline du témoin (formal/Temoins.lean, data/temoins.json).

Chaque théorème de formal/*.lean doit avoir une entrée dans le registre
data/temoins.json. Une contradiction (théorème qui conclut `False`) n'est
affirmée que si un témoin est prouvé dans formal/Temoins.lean ; sinon son
statut est « temoin_a_etablir ». Le script vérifie :

1. une entrée, et une seule, par théorème de formal/ ;
2. des statuts connus ; nature « contradiction » si et seulement si le
   théorème conclut `False` ;
3. pour tout statut tranché, au moins un théorème témoin, et chaque témoin
   cité existe dans formal/Temoins.lean ;
4. la cohérence avec data/formal_proofs.json (la preuve citée contient le
   théorème) ;
5. aucun `sorry` dans formal/Temoins.lean ; avec --lean, la compilation du
   fichier par Lean, sans avertissement `sorry`.

Sortie : un bilan par statut ; code de retour 1 en cas d'erreur.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FORMAL = PROJECT_ROOT / "formal"
REGISTRE = PROJECT_ROOT / "data" / "temoins.json"
PROOFS = PROJECT_ROOT / "data" / "formal_proofs.json"
TEMOINS_LEAN = "Temoins.lean"

STATUTS_SANS_TEMOIN = {"a_relire", "temoin_a_etablir"}

THEOREM = re.compile(r"^theorem\s+([A-Za-z_][\w']*)(.*?):=", re.S | re.M)


def sans_commentaires(src: str) -> str:
    src = re.sub(r"/-.*?-/", " ", src, flags=re.S)
    return re.sub(r"--[^\n]*", " ", src)


def theoremes(src: str) -> dict[str, bool]:
    """nom -> conclut False ? (énoncé lu jusqu'au premier `:=`)."""
    out = {}
    for m in THEOREM.finditer(sans_commentaires(src)):
        enonce = m.group(2)
        out[m.group(1)] = bool(re.search(r":\s*False\s*$", enonce.rstrip()))
    return out


def theoremes_temoins(src: str) -> set[str]:
    """Noms qualifiés `Temoins.x` des théorèmes de formal/Temoins.lean."""
    return {f"Temoins.{n}" for n in theoremes(src)}


def verifier(root: Path = PROJECT_ROOT, lean: bool = False) -> dict:
    formal = root / "formal"
    erreurs: list[str] = []
    reg = json.loads((root / "data" / "temoins.json").read_text(encoding="utf-8"))
    statuts = set(reg["statuts"])
    entrees = reg["entrees"]

    cibles: dict[str, bool] = {}
    for f in sorted(formal.glob("*.lean")):
        if f.name == TEMOINS_LEAN:
            continue
        for nom, faux in theoremes(f.read_text(encoding="utf-8")).items():
            cibles[nom] = cibles.get(nom, False) or faux
    tem_path = formal / TEMOINS_LEAN
    tem_src = tem_path.read_text(encoding="utf-8") if tem_path.exists() else ""
    temoins = theoremes_temoins(tem_src)
    if not tem_src:
        erreurs.append(f"{TEMOINS_LEAN} introuvable")
    if re.search(r"\bsorry\b", sans_commentaires(tem_src)):
        erreurs.append(f"{TEMOINS_LEAN} contient `sorry`")

    preuves = {}
    if (root / "data" / "formal_proofs.json").exists():
        data = json.loads((root / "data" / "formal_proofs.json").read_text(encoding="utf-8"))
        preuves = {p["id"]: p.get("lean4", "") for p in data.get("proofs", [])}

    vus = Counter(e["theoreme"] for e in entrees)
    for nom, n in vus.items():
        if n > 1:
            erreurs.append(f"{nom} : {n} entrées dans le registre")
    for nom in sorted(set(cibles) - set(vus)):
        erreurs.append(f"{nom} : théorème de formal/ absent du registre")
    for e in entrees:
        nom, st = e["theoreme"], e["statut"]
        if nom not in cibles:
            erreurs.append(f"{nom} : entrée du registre sans théorème dans formal/")
            continue
        if st not in statuts:
            erreurs.append(f"{nom} : statut inconnu « {st} »")
        if (e.get("nature") == "contradiction") != cibles[nom]:
            erreurs.append(f"{nom} : nature « {e.get('nature')} » incohérente avec la conclusion "
                           f"({'False' if cibles[nom] else 'autre'})")
        if cibles[nom] and st == "a_relire":
            erreurs.append(f"{nom} : contradiction sans témoin, statut attendu « temoin_a_etablir »")
        if st not in STATUTS_SANS_TEMOIN and not e.get("temoins"):
            erreurs.append(f"{nom} : statut « {st} » sans théorème témoin")
        for t in e.get("temoins", []):
            if t not in temoins:
                erreurs.append(f"{nom} : témoin {t} absent de {TEMOINS_LEAN}")
        if preuves:
            pid = e.get("preuve")
            if pid not in preuves:
                erreurs.append(f"{nom} : preuve {pid} absente de formal_proofs.json")
            elif not re.search(rf"theorem\s+{re.escape(nom)}\b", preuves[pid]):
                erreurs.append(f"{nom} : absent du Lean de la preuve {pid}")

    compile_ok = None
    if lean:
        exe = shutil.which("lean")
        if exe is None:
            erreurs.append("--lean demandé, mais `lean` est introuvable")
        else:
            r = subprocess.run([exe, str(tem_path)], capture_output=True, text=True)
            sortie = r.stdout + r.stderr
            compile_ok = r.returncode == 0 and "declaration uses 'sorry'" not in sortie
            if not compile_ok:
                erreurs.append(f"compilation de {TEMOINS_LEAN} : {sortie.strip()[:2000]}")

    bilan = Counter(e["statut"] for e in entrees)
    return {
        "theoremes": len(cibles),
        "contradictions": sum(cibles.values()),
        "temoins_lean": len(temoins),
        "par_statut": dict(sorted(bilan.items())),
        "temoin_a_etablir": [e["theoreme"] for e in entrees if e["statut"] == "temoin_a_etablir"],
        "compilation_lean": compile_ok,
        "erreurs": erreurs,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--lean", action="store_true", help="compiler formal/Temoins.lean avec Lean")
    ap.add_argument("--json", action="store_true", help="bilan au format JSON")
    a = ap.parse_args(argv)
    r = verifier(lean=a.lean)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(f"{r['theoremes']} théorèmes, dont {r['contradictions']} contradictions ; "
              f"{r['temoins_lean']} théorèmes dans {TEMOINS_LEAN}")
        for st, n in r["par_statut"].items():
            print(f"  {st:30} {n}")
        if r["temoin_a_etablir"]:
            print("Contradictions sans témoin :", ", ".join(r["temoin_a_etablir"]))
        if r["compilation_lean"] is not None:
            print("Compilation Lean :", "OK" if r["compilation_lean"] else "ÉCHEC")
        for e in r["erreurs"]:
            print("ERREUR", e)
    return 1 if r["erreurs"] else 0


if __name__ == "__main__":
    sys.exit(main())
