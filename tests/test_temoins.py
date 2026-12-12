"""Tests de la discipline du témoin (formal/Temoins.lean, data/temoins.json)."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts import build_proofs_dashboard, verifier_temoins

ROOT = Path(__file__).resolve().parents[1]


def _copie() -> Path:
    """Copie minimale du dépôt : formal/ et les deux fichiers de data/ utiles."""
    tmp = Path(tempfile.mkdtemp())
    shutil.copytree(ROOT / "formal", tmp / "formal")
    (tmp / "data").mkdir()
    for f in ("temoins.json", "formal_proofs.json"):
        shutil.copy(ROOT / "data" / f, tmp / "data" / f)
    return tmp


def _registre(root: Path) -> dict:
    return json.loads((root / "data" / "temoins.json").read_text(encoding="utf-8"))


def _ecrire(root: Path, reg: dict) -> None:
    (root / "data" / "temoins.json").write_text(json.dumps(reg, ensure_ascii=False), encoding="utf-8")


class TestVerifierTemoins(unittest.TestCase):
    def test_depot_coherent(self):
        r = verifier_temoins.verifier(ROOT)
        self.assertEqual(r["erreurs"], [])
        self.assertEqual(r["theoremes"], 21)
        self.assertEqual(r["contradictions"], 8)
        self.assertEqual(r["par_statut"]["resolu_par_priorite"], 1)
        self.assertEqual(sorted(r["temoin_a_etablir"]),
                         ["conso_l221_20_vs_21_unsat", "route_probatoire_stage_vs_invalidation"])

    def test_theoreme_absent_du_registre(self):
        root = _copie()
        reg = _registre(root)
        reg["entrees"] = [e for e in reg["entrees"] if e["theoreme"] != "cgi_219_falaise_is_pme"]
        _ecrire(root, reg)
        err = verifier_temoins.verifier(root)["erreurs"]
        self.assertIn("cgi_219_falaise_is_pme : théorème de formal/ absent du registre", err)

    def test_temoin_inexistant(self):
        root = _copie()
        reg = _registre(root)
        for e in reg["entrees"]:
            if e["theoreme"] == "l1234_12_vs_13_force_majeure_conflict":
                e["temoins"].append("Temoins.inexistant")
        _ecrire(root, reg)
        err = verifier_temoins.verifier(root)["erreurs"]
        self.assertTrue(any("Temoins.inexistant absent" in x for x in err), err)

    def test_contradiction_sans_temoin_doit_etre_signalee(self):
        root = _copie()
        reg = _registre(root)
        for e in reg["entrees"]:
            if e["theoreme"] == "conso_l221_20_vs_21_unsat":
                e["statut"] = "a_relire"
            if e["theoreme"] == "l1221_25_prevenance_4mois_unsat":
                e["temoins"] = []
        _ecrire(root, reg)
        err = verifier_temoins.verifier(root)["erreurs"]
        self.assertTrue(any("statut attendu « temoin_a_etablir »" in x for x in err), err)
        self.assertTrue(any("l1221_25_prevenance_4mois_unsat : statut « issue_prevue_par_le_texte » sans théorème témoin" in x
                            for x in err), err)

    def test_nature_incoherente(self):
        root = _copie()
        reg = _registre(root)
        for e in reg["entrees"]:
            if e["theoreme"] == "penal_132_9_gap_delit_1an":
                e["nature"] = "contradiction"
        _ecrire(root, reg)
        err = verifier_temoins.verifier(root)["erreurs"]
        self.assertTrue(any(x.startswith("penal_132_9_gap_delit_1an : nature") for x in err), err)

    def test_sorry_refuse(self):
        root = _copie()
        f = root / "formal" / "Temoins.lean"
        f.write_text(f.read_text(encoding="utf-8").replace(
            "theorem cdd_aucun_temoin : ∀ p : Nat, ¬ (p ≤ 30 ∧ p > 30) := by omega",
            "theorem cdd_aucun_temoin : ∀ p : Nat, ¬ (p ≤ 30 ∧ p > 30) := by sorry"), encoding="utf-8")
        err = verifier_temoins.verifier(root)["erreurs"]
        self.assertIn("Temoins.lean contient `sorry`", err)

    @unittest.skipUnless(shutil.which("lean"), "Lean absent")
    def test_compilation_lean(self):
        r = verifier_temoins.verifier(ROOT, lean=True)
        self.assertTrue(r["compilation_lean"], r["erreurs"])


class TestPageTemoins(unittest.TestCase):
    def test_badges_et_bandeau(self):
        out = Path(tempfile.mkdtemp()) / "proofs.html"
        build_proofs_dashboard.build_proofs_dashboard(out_html=out)
        s = out.read_text(encoding="utf-8")
        self.assertIn("Témoin : Résolu par une règle de priorité", s)
        self.assertIn("Sur 8 contradictions affirmées", s)
        self.assertIn("Temoins.fm_resolu_par_priorite", s)
        self.assertEqual(s.count('<div class="temoin">'), 16)

    def test_sans_registre(self):
        tmp = Path(tempfile.mkdtemp())
        out = tmp / "proofs.html"
        build_proofs_dashboard.build_proofs_dashboard(out_html=out, temoins_json=tmp / "absent.json")
        s = out.read_text(encoding="utf-8")
        self.assertNotIn('<div class="temoin">', s)
        self.assertNotIn("temoin-banner\">", s)


if __name__ == "__main__":
    unittest.main()
