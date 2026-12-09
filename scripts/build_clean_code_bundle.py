#!/usr/bin/env python3
"""
Construit un paquet source 100 % neutre, autonome et reproductible (sans aucune mention
externe ni référence à un dépôt GitHub) pour accompagner les envois DILA / SGG / Commission des lois :
  - dila_contribution/04_DroitFrancaisPreuves.lean       (16 théorèmes Lean 4 core autonomes)
  - dila_contribution/05_code_source_audit_legi.zip      (scripts Python + README reproductibilité)
"""
from __future__ import annotations
from pathlib import Path
import re
import zipfile

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = PROJECT_ROOT / "dila_contribution"


def _sanitize_neutral(text: str) -> str:
    """Supprime toute mention de nom de projet personnel ou de dépôt GitHub."""
    text = re.sub(r"Projet Legi-Milei V[\d.]+", "Audit formel du droit francais (Open Data DILA)", text, flags=re.IGNORECASE)
    text = re.sub(r"legi[-_]milei[-_a-z0-9]*", "audit_legi", text, flags=re.IGNORECASE)
    text = re.sub(r"https?://[^\s\"']*github[^\s\"']*", "https://www.legifrance.gouv.fr", text, flags=re.IGNORECASE)
    return text


def build_clean_code_bundle() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Fichier Lean 4 autonome nettoyé (en PJ directe ET dans le ZIP)
    lean_raw = (PROJECT_ROOT / "formal" / "DroitFrancaisPreuves.lean").read_text(encoding="utf-8")
    lean_clean = _sanitize_neutral(lean_raw)
    lean_out = OUT_DIR / "04_DroitFrancaisPreuves.lean"
    lean_out.write_text(lean_clean, encoding="utf-8")

    # 2. Fichiers Python nécessaires pour exécuter le linter statique et les 16 preuves SymPy
    bundle_files = {
        "pipeline/__init__.py": "",
        "pipeline/codes.py": _sanitize_neutral((PROJECT_ROOT / "pipeline" / "codes.py").read_text(encoding="utf-8")),
        "scripts/__init__.py": "",
        "scripts/audit_jurisprudence.py": _sanitize_neutral((PROJECT_ROOT / "scripts" / "audit_jurisprudence.py").read_text(encoding="utf-8")),
        "scripts/legi_linter.py": _sanitize_neutral((PROJECT_ROOT / "scripts" / "legi_linter.py").read_text(encoding="utf-8")),
        "scripts/prove_code_travail.py": _sanitize_neutral((PROJECT_ROOT / "scripts" / "prove_code_travail.py").read_text(encoding="utf-8")),
        "scripts/prove_french_law.py": _sanitize_neutral((PROJECT_ROOT / "scripts" / "prove_french_law.py").read_text(encoding="utf-8")),
        "formal/DroitFrancaisPreuves.lean": lean_clean,
        "README_reproductibilite.txt": (
            "AUDIT AUTOMATISE DE COHERENCE DES 69 CODES OFFICIELS FRANCAIS (OPEN DATA DILA)\n"
            "===============================================================================\n\n"
            "Contenu de cette archive (100 % autonome, Python 3.11+ + SymPy) :\n"
            "  - scripts/legi_linter.py        : compilateur statique 5 familles sur l'archive officielle\n"
            "                                    Freemium_legi_global_*.tar.gz et Freemium_constit_global_*.tar.gz\n"
            "                                    (renvois abroges, decrets orphelins, institutions supprimees,\n"
            "                                    francs, QPC, numerotation interne, mots doubles, guillemets).\n"
            "  - scripts/prove_french_law.py   : verification symbolique exacte par SymPy des 16 anomalies\n"
            "                                    formelles de fond sur 11 codes (inclut prove_code_travail.py).\n"
            "  - formal/DroitFrancaisPreuves.lean : les 16 memes theoremes formalises en Lean 4 core\n"
            "                                    (sans dependance Mathlib ; copiables directement sur\n"
            "                                    https://live.lean-lang.org/ pour verification instantanee).\n"
            "  - pipeline/codes.py             : referentiel des 69 codes officiels (identifiants LEGITEXT).\n\n"
            "Commandes d'execution :\n"
            "  1) Linter statique (0 EUR, 1 passe streaming sur les archives DILA) :\n"
            "     python scripts/legi_linter.py --tar /chemin/Freemium_legi_global_*.tar.gz \\\n"
            "                                   --constit-tar /chemin/Freemium_constit_global_*.tar.gz\n\n"
            "  2) Verification formelle SymPy des 16 theoremes de fond (necessite sympy) :\n"
            "     python scripts/prove_french_law.py\n"
        ),
    }

    # Vérification stricte anti-fuite avant création du ZIP
    for fname, content in bundle_files.items():
        low = content.lower()
        for banned in ("milei", "github", "anonyme2704"):
            if banned in low:
                raise AssertionError(f"Mention interdite '{banned}' détectée dans {fname}")

    zip_out = OUT_DIR / "05_code_source_audit_legi.zip"
    with zipfile.ZipFile(zip_out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, content in bundle_files.items():
            zf.writestr(arcname, content.encode("utf-8"))

    # 3. Fichier texte unique 100 % compatible pare-feu RIE / Assemblée (.txt uniquement, Python pur, sans Lean)
    readme_py_only = (
        "AUDIT AUTOMATISE DE COHERENCE DES 69 CODES OFFICIELS FRANCAIS (OPEN DATA DILA)\n"
        "===============================================================================\n\n"
        "Contenu de ce fichier (100 % texte brut, scripts Python 3.11+ reproductibles) :\n"
        "  1. scripts/legi_linter.py      : analyseur statique 5 familles sur les archives officielles\n"
        "                                   Freemium_legi_global_*.tar.gz et Freemium_constit_global_*.tar.gz\n"
        "                                   (renvois abroges, decrets orphelins, institutions supprimees,\n"
        "                                   francs, QPC, numerotation interne, mots doubles, guillemets).\n"
        "  2. scripts/prove_french_law.py & scripts/prove_code_travail.py : verification automatisee en Python\n"
        "                                   des 16 anomalies logiques et arithmetiques de fond sur 11 codes.\n"
    )
    def _strip_lean_blocks(py_src: str) -> str:
        # Retire les blocs lean_N = """...""" et commentaires Lean du .txt institutionnel
        py_src = re.sub(r'\n\s*lean_\d+\s*=\s*""".*?"""', "", py_src, flags=re.DOTALL)
        py_src = re.sub(r'\n\s*"lean4":\s*lean_\d+,?', "", py_src)
        py_src = re.sub(r'\n\s*lean_(?:file_content|full)\s*=\s*\(.*?\n\s*\)', "", py_src, flags=re.DOTALL)
        py_src = re.sub(r'\n\s*"lean4_source":\s*lean_(?:file_content|full),?', "", py_src)
        py_src = re.sub(r"(?im)^.*lean.*$", "", py_src)
        py_src = re.sub(r"\n{3,}", "\n\n", py_src)
        return py_src

    txt_sections = [
        ("MODE D'EMPLOI & REPRODUCTIBILITE", readme_py_only),
        ("1. ANALYSEUR STATIQUE 5 FAMILLES SUR LEGI & CONSTIT (scripts/legi_linter.py)", _strip_lean_blocks(bundle_files["scripts/legi_linter.py"])),
        ("2. VERIFICATION PYTHON DES 16 ANOMALIES DE FOND - 11 CODES (scripts/prove_french_law.py)", _strip_lean_blocks(bundle_files["scripts/prove_french_law.py"])),
        ("3. VERIFICATION PYTHON - BLOC CODE DU TRAVAIL (scripts/prove_code_travail.py)", _strip_lean_blocks(bundle_files["scripts/prove_code_travail.py"])),
    ]
    txt_parts = []
    for title, body in txt_sections:
        sep = "=" * 88
        txt_parts.append(f"{sep}\n{title}\n{sep}\n\n{body.strip()}\n")
    txt_content = "\n\n".join(txt_parts)
    for banned in ("milei", "github", "anonyme2704", "lean"):
        if banned in txt_content.lower():
            raise AssertionError(f"Mention interdite '{banned}' détectée dans le .txt consolidé")

    txt_out = OUT_DIR / "04_code_source_audit_legi.txt"
    txt_out.write_text(txt_content, encoding="utf-8")

    print(f"Paquet code propre généré :")
    print(f"  • {txt_out.name} ({txt_out.stat().st_size // 1024} Ko, 100 % .txt Python pur, 0 mention externe)")


if __name__ == "__main__":
    build_clean_code_bundle()
