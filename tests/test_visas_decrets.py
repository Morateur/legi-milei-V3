"""Tests des visas des textes réglementaires (scripts/visas_legi.py) et de leur usage dans l'audit des décrets manquants."""
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import audit_missing_decrees as amd
from scripts import visas_legi as vl


def texte_version(cid, version_id, nature, etat, titre, visas):
    return (
        f"<TEXTE_VERSION><META><META_COMMUN><ID>{version_id}</ID><NATURE>{nature}</NATURE></META_COMMUN>"
        f"<META_SPEC><META_TEXTE_CHRONICLE><CID>{cid}</CID></META_TEXTE_CHRONICLE><META_TEXTE_VERSION>"
        f"<TITRE>{titre}</TITRE><TITREFULL>{titre}</TITREFULL><ETAT>{etat}</ETAT></META_TEXTE_VERSION>"
        f"</META_SPEC></META><VISAS><CONTENU>{visas}</CONTENU></VISAS></TEXTE_VERSION>"
    ).encode("utf-8")


DOCS = [
    # Décret en vigueur pris pour l'application de L. 6113-1
    texte_version("JORFTEXT_D1", "LEGITEXT_D1", "DECRET", "VIGUEUR",
                  "Décret n° 2019-1 pris pour l'application de l'article L. 6113-1 du code du travail",
                  "<p>Vu le code du travail, notamment son article L. 6113-1 ;</p><p>Vu l'avis du Conseil d'Etat ;</p>"),
    # Décret abrogé : ignoré
    texte_version("JORFTEXT_D2", "LEGITEXT_D2", "DECRET", "ABROGE", "Décret n° 2001-2",
                  "<p>Vu le code du travail, notamment son article L. 6113-3 ;</p>"),
    # Arrêté en vigueur : compte à part
    texte_version("JORFTEXT_A1", "LEGITEXT_A1", "ARRETE", "VIGUEUR", "Arrêté du 1er janvier 2020",
                  "<p>Vu le code du travail, notamment ses articles L. 6113-3 et R. 9000-1 à R. 9000-3 ;</p>"),
    # Deux versions d'un même décret : l'une abrogée, l'autre en vigueur -> texte actif
    texte_version("JORFTEXT_D3", "LEGITEXT_D3a", "DECRET", "ABROGE", "Décret n° 2010-3",
                  "<p>Vu le code de l'environnement, notamment son article L. 414-1 ;</p>"),
    texte_version("JORFTEXT_D3", "LEGITEXT_D3b", "DECRET", "VIGUEUR", "Décret n° 2010-3",
                  "<p>Vu le code civil, notamment son article 1er ;</p>"),
    # Un code n'est pas un texte réglementaire
    texte_version("LEGITEXT_CODE", "LEGITEXT_CODE", "CODE", "VIGUEUR", "Code du travail",
                  "<p>Vu le code du travail, notamment son article L. 6113-5 ;</p>"),
]


class TestVisas(unittest.TestCase):
    def test_clauses_et_articles_vises(self):
        visas = ("Vu le code de l'environnement, notamment ses articles L. 414-1 et R. 414-1 à R. 414-7 ; "
                 "Vu la loi n° 78-17 du 6 janvier 1978 ; Vu le code civil, notamment son article 1er")
        clauses = vl.split_visa_clauses(visas)
        self.assertEqual(len(clauses), 3)
        self.assertEqual(vl.articles_vises(clauses[0]),
                         [("code_environnement", "L414-1"), ("code_environnement", "R414-1"),
                          ("code_environnement", "R414-7")])
        self.assertEqual(vl.articles_vises(clauses[1]), [])  # loi non codifiée : hors périmètre
        self.assertEqual(vl.articles_vises(clauses[2]), [("code_civil", "1")])
        self.assertEqual(vl.articles_vises("Vu l'avis du Conseil d'Etat"), [])

    def test_parse_texte_version(self):
        rec = vl.parse_texte_version(DOCS[0])
        self.assertEqual((rec["texte_cid"], rec["nature"], rec["etat"]), ("JORFTEXT_D1", "DECRET", "VIGUEUR"))
        self.assertTrue(rec["pris_pour_application"])
        self.assertIsNone(vl.parse_texte_version(DOCS[-1]))  # nature CODE
        self.assertIsNone(vl.parse_texte_version(b"<pas du xml"))

    def test_relations_textes_actifs_seulement(self):
        rels, stats = vl.build_visa_relations(DOCS)
        got = {(r["texte_cid"], r["code_slug"], r["norm_num"]) for r in rels}
        self.assertEqual(got, {
            ("JORFTEXT_D1", "code_travail", "L6113-1"),
            ("JORFTEXT_A1", "code_travail", "L6113-3"),
            ("JORFTEXT_A1", "code_travail", "R9000-1"),
            ("JORFTEXT_A1", "code_travail", "R9000-3"),
            # D3 est actif, mais seuls les visas de sa version en vigueur comptent
            ("JORFTEXT_D3", "code_civil", "1"),
        })
        self.assertEqual(stats["textes_reglementaires_actifs"], 3)
        self.assertEqual(stats["versions_lues"], len(DOCS))

    def test_extraction_depuis_archive_et_index(self):
        with tempfile.TemporaryDirectory() as d:
            tar_path = Path(d) / "mini.tar.gz"
            with tarfile.open(tar_path, "w:gz") as tar:
                for i, data in enumerate(DOCS):
                    ti = tarfile.TarInfo(f"legi/global/x/T{i}/texte/version/T{i}.xml")
                    ti.size = len(data)
                    tar.addfile(ti, io.BytesIO(data))
                art = b"<ARTICLE/>"
                ti = tarfile.TarInfo("legi/global/x/A/article/LEGIARTI_X.xml")
                ti.size = len(art)
                tar.addfile(ti, io.BytesIO(art))
            rels, stats = vl.extract_visa_relations(tar_path, progress_every=0)
            self.assertEqual(stats["versions_lues"], len(DOCS))  # le fichier article est ignoré
            out = Path(d) / "visas.json"
            vl.save_visa_relations(rels, stats, out, archive=tar_path.name)
            idx = vl.load_visas_index(out)
        self.assertEqual((idx[("code_travail", "L6113-1")]["decrets"], idx[("code_travail", "L6113-1")]["arretes"]), (1, 0))
        self.assertEqual((idx[("code_travail", "L6113-3")]["decrets"], idx[("code_travail", "L6113-3")]["arretes"]), (0, 1))
        self.assertNotIn(("code_travail", "L6113-5"), idx)


def _vigueur_code_travail():
    arts = [
        {"code_slug": "code_travail", "num": f"R9000-{i}", "norm_num": f"R9000-{i}", "art_id": f"LEGIARTI_R{i}",
         "text": "Les dispositions réglementaires s'appliquent aux employeurs.", "date_debut": "2015-01-01"}
        for i in range(1, 26)
    ]
    for num in ("L6113-1", "L6113-3", "L6113-5"):
        arts.append({
            "code_slug": "code_travail", "num": num, "norm_num": num, "art_id": f"LEGIARTI_{num}",
            "text": "La contribution est due par les employeurs. Un décret en Conseil d'État fixe les modalités "
                    "de calcul de la contribution.",
            "date_debut": "2019-01-01", "section_path": "Livre I",
        })
    return arts


class TestDecretsManquantsAvecVisas(unittest.TestCase):
    def setUp(self):
        self.vigueur = _vigueur_code_travail()
        self.index = {
            ("code_travail", "L6113-1"): {"decrets": 1, "arretes": 0, "autres": 0, "exemples": ["Décret n° 2019-1"]},
            ("code_travail", "L6113-3"): {"decrets": 0, "arretes": 2, "autres": 0, "exemples": ["Arrêté du 1er janvier 2020"]},
        }

    def test_sans_visas_comportement_inchange(self):
        p2 = amd.scan_codified_l_without_reg(self.vigueur)
        self.assertEqual({c["norm_num"] for c in p2["candidates"]}, {"L6113-1", "L6113-3", "L6113-5"})
        self.assertNotIn("covered_by_decree_visas", p2["stats"])
        self.assertTrue(all(c["visas_decrets"] is None for c in p2["candidates"]))

    def test_vise_par_un_decret_ecarte_vise_par_arrete_signale(self):
        p2 = amd.scan_codified_l_without_reg(self.vigueur, visas_index=self.index)
        cands = {c["norm_num"]: c for c in p2["candidates"]}
        self.assertEqual(set(cands), {"L6113-3", "L6113-5"})
        self.assertEqual(p2["stats"]["covered_by_decree_visas"], 1)
        self.assertEqual(p2["stats"]["candidates_vises_par_arretes_seulement"], 1)
        self.assertEqual(cands["L6113-3"]["visas_arretes"], 2)
        self.assertEqual(cands["L6113-3"]["visas_exemples"], ["Arrêté du 1er janvier 2020"])
        self.assertEqual((cands["L6113-5"]["visas_decrets"], cands["L6113-5"]["visas_arretes"]), (0, 0))

    def test_ligne_de_commande_avec_fichier_de_visas(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            cache = d / "vigueur.json"
            cache.write_text(json.dumps(self.vigueur), encoding="utf-8")
            temporal = d / "temporal.json"
            temporal.write_text("{}", encoding="utf-8")
            rels, stats = vl.build_visa_relations(DOCS)
            visas = d / "visas.json"
            vl.save_visa_relations(rels, stats, visas)
            out = d / "rapport.json"
            stub_p1 = {"total_frozen_2222": 0, "legislative_frozen": 0, "brand_new_never_in_force": 0,
                       "frozen_gt_2y": 0, "frozen_gt_5y": 0}
            with patch.object(amd, "VIGUEUR_CACHE_PATH", cache), patch.object(amd, "TEMPORAL_CACHE_PATH", temporal), \
                    patch.object(amd, "analyze_frozen_2222", return_value=stub_p1), patch("builtins.print"):
                self.assertEqual(amd.main(["--visas", str(visas), "--output", str(out)]), 0)
            report = json.loads(out.read_text(encoding="utf-8"))
        st = report["piste2_missing_reg_in_codes"]["stats"]
        self.assertEqual(st["covered_by_decree_visas"], 1)
        self.assertEqual(st["uncovered_in_code_candidates"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
