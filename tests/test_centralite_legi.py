"""Tests de la centralité LEGI (scripts/centralite_legi.py, v3) sur des mini-archives synthétiques."""
import io
import json
import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline import extractor, orchestrator, prompting
from scripts import audit_centralite_legi as acl
from scripts import centralite_legi as cl


def art_xml(aid, etat, cid, num, tms=(), versions=(), liens=(), title="Texte"):
    tm_xml = ""
    for sid in reversed(tms):
        tm_xml = f'<TM><TITRE_TM id="{sid}">titre {sid}</TITRE_TM>{tm_xml}</TM>'
    vers = "".join(f'<VERSION etat="X"><LIEN_ART id="{v}" etat="X"/></VERSION>' for v in versions)
    lks = "".join(f'<LIEN id="{i}" sens="{s}" typelien="{t}">x</LIEN>' for s, t, i in liens)
    return (
        f"<ARTICLE><META><META_COMMUN><ID>{aid}</ID></META_COMMUN>"
        f"<META_SPEC><META_ARTICLE><ETAT>{etat}</ETAT><NUM>{num}</NUM></META_ARTICLE></META_SPEC></META>"
        f'<CONTEXTE><TEXTE cid="{cid}"><TITRE_TXT c_titre_court="{title}."/>{tm_xml}</TEXTE></CONTEXTE>'
        f"<VERSIONS>{vers}</VERSIONS><LIENS>{lks}</LIENS></ARTICLE>"
    ).encode()


def texte_xml(cid, etat):
    return (
        f"<TEXTE_VERSION><META><META_COMMUN><ID>{cid}</ID></META_COMMUN><META_SPEC>"
        f"<META_TEXTE_CHRONICLE><CID>{cid}</CID></META_TEXTE_CHRONICLE>"
        f"<META_TEXTE_VERSION><ETAT>{etat}</ETAT></META_TEXTE_VERSION></META_SPEC></META></TEXTE_VERSION>"
    ).encode()


T1, T2, TDEAD = "LEGITEXT_T1", "JORFTEXT_T2", "JORFTEXT_DEAD"
S0, S1, S2 = "LEGISCTA_S0", "LEGISCTA_S1", "LEGISCTA_S2"
P = "legi/global/code_et_TNC_en_vigueur/TNC_en_vigueur/JORF/TEXT/00/{cid}/{kind}/{name}.xml"

TEXTES = {T1: "VIGUEUR", T2: "VIGUEUR", TDEAD: "ABROGE"}
ARTICLES = [
    # (id, etat, cid, num, sections, versions, liens)
    ("LEGIARTI_A", "VIGUEUR", T1, "L1", (S0, S1), ("LEGIARTI_A",), [("source", "CITATION", "LEGIARTI_B")]),
    ("LEGIARTI_B", "VIGUEUR", T1, "L2", (S0, S1), ("LEGIARTI_B_OLD", "LEGIARTI_B"),
     [("cible", "CITATION", "LEGIARTI_A"), ("source", "CITATION", "LEGIARTI_B_OLD")]),
    ("LEGIARTI_B_OLD", "MODIFIE", T1, "L2", (S0, S1), ("LEGIARTI_B_OLD", "LEGIARTI_B"), []),
    ("LEGIARTI_C", "VIGUEUR", T2, "1", (), (), [("source", "CITATION", "LEGIARTI_B_OLD")]),
    ("LEGIARTI_D", "VIGUEUR", T2, "2", (), (),
     [("source", "CITATION", "LEGIARTI_B_OLD"), ("source", "CITATION", "LEGIARTI_B")]),
    ("LEGIARTI_E", "ABROGE", T2, "3", (), (), [("source", "CITATION", "LEGIARTI_B")]),
    ("LEGIARTI_F", "VIGUEUR", TDEAD, "1", (), (), [("source", "CITATION", "LEGIARTI_B")]),
    ("LEGIARTI_G", "ABROGE_DIFF", T1, "L3", (S0, S2), (), [("source", "CITATION", "LEGIARTI_B")]),
    ("LEGIARTI_H", "VIGUEUR", T2, "4", (), (),
     [("source", "CODIFICATION", "LEGIARTI_B"), ("source", "APPLICATION", "LEGIARTI_A")]),
    ("LEGIARTI_I", "VIGUEUR", T2, "5", (), (), [("source", "CITATION", "LEGIARTI_X_ABSENT")]),
    ("LEGIARTI_K", "VIGUEUR", T1, "L4", (S0, S2), ("LEGIARTI_X_ABSENT", "LEGIARTI_K"), []),
    ("LEGIARTI_DEAD", "ABROGE", T1, "L9", (S0, S1), (), []),
    ("LEGIARTI_J", "VIGUEUR", T2, "6", (), (),
     [("source", "CITATION", "LEGIARTI_DEAD"), ("source", "CITATION", "LEGIARTI_NOWHERE")]),
    ("LEGIARTI_A2", "VIGUEUR", T1, "L5", (S0,), (), [("source", "CITATION", "LEGIARTI_B")]),
]


def build_tar(dirpath: Path) -> Path:
    tar_path = dirpath / "mini_legi.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tar:
        def add(name, data):
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))
        for cid, etat in TEXTES.items():
            add(P.format(cid=cid, kind="texte/version", name=cid), texte_xml(cid, etat))
        for aid, etat, cid, num, tms, vers, liens in ARTICLES:
            add(P.format(cid=cid, kind="article", name=aid), art_xml(aid, etat, cid, num, tms, vers, liens))
        add("legi/global/autre/fichier.xml", b"<AUTRE/>")
    return tar_path


class TestCentralite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tar = build_tar(Path(cls.tmp.name))
        cls.idx = cl.build_index(cls.tar, {S0, S1, S2}, progress_every=0)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_sens_source_et_non_cible(self):
        # B porte un lien sens="cible" vers A (= A cite B) : il ne doit PAS créditer A.
        # A n'est cité que par H (APPLICATION).
        self.assertEqual(self.idx.lineage_in["LEGIARTI_A"], 1)
        self.assertEqual(self.idx.exact_in["LEGIARTI_A"], 1)

    def test_lignee_dedoublonnage_sources(self):
        # B est cité par A (interne), C (via B_OLD), D (deux liens, compté une fois), G, A2.
        self.assertEqual(self.idx.lineage_in["LEGIARTI_B"], 5)
        self.assertEqual(self.idx.int_in["LEGIARTI_B"], 1)
        self.assertEqual(self.idx.ext_in["LEGIARTI_B"], 4)
        # Liens exacts vers B : A, D, G, A2 (C pointe vers l'ancienne version)
        self.assertEqual(self.idx.exact_in["LEGIARTI_B"], 4)
        self.assertEqual(self.idx.stats["doublons_meme_article_cite"], 1)

    def test_sources_exclues(self):
        # E (ABROGE) : liens non lus ; F (texte parent ABROGE) : lien ignoré
        self.assertEqual(self.idx.stats["liens_ignores_source_non_active"], 1)
        self.assertNotIn("LEGIARTI_F", self.idx.active)
        self.assertIn("LEGIARTI_G", self.idx.active)  # ABROGE_DIFF compte

    def test_auto_citation_et_cibles_mortes(self):
        self.assertEqual(self.idx.stats["auto_citations_ignorees"], 1)  # B -> B_OLD
        self.assertEqual(self.idx.stats["liens_vers_lignee_morte"], 1)  # J -> DEAD
        self.assertEqual(self.idx.stats["liens_vers_id_absent"], 1)  # J -> NOWHERE

    def test_id_absent_resolu_par_lignee(self):
        self.assertEqual(self.idx.lineage_in["LEGIARTI_K"], 1)
        self.assertEqual(self.idx.exact_in["LEGIARTI_K"], 0)

    def test_filtre_types(self):
        self.assertEqual(self.idx.stats["liens_lus_CODIFICATION"], 0)
        self.assertEqual(self.idx.stats["liens_lus_APPLICATION"], 1)

    def test_section_feuille_et_totaux(self):
        self.assertEqual(self.idx.articles["LEGIARTI_A"].leaf, S1)
        self.assertEqual(self.idx.articles["LEGIARTI_A2"].leaf, S0)
        st = self.idx.section_stats()
        self.assertEqual(st[S1], {"nb_articles_mappes": 2, "citations_externes_total": 5,
                                  "citations_externes_max": 4, "citations_internes_total": 1,
                                  "textes_citants_externes": 2, "citations_a_risque_total": 0})
        self.assertEqual(st[S2], {"nb_articles_mappes": 2, "citations_externes_total": 1,
                                  "citations_externes_max": 1, "citations_internes_total": 0,
                                  "textes_citants_externes": 1, "citations_a_risque_total": 0})
        self.assertEqual(st[S0]["nb_articles_mappes"], 1)
        self.assertEqual(st[S0]["citations_externes_total"], 0)

    def test_index_global_coherent(self):
        g = self.idx.global_section_index()
        st = self.idx.section_stats()
        for sid in (S1, S2):
            for k in ("nb_articles_mappes", "citations_externes_total", "citations_internes_total"):
                self.assertEqual(g[sid][k], st[sid][k])

    def test_lignes_articles(self):
        rows = {r["article_id"]: r for r in self.idx.article_rows()}
        self.assertEqual(set(rows), {"LEGIARTI_A", "LEGIARTI_B", "LEGIARTI_K"})
        self.assertEqual(rows["LEGIARTI_B"]["nb_textes_citants"], 2)
        self.assertEqual(rows["LEGIARTI_B"]["code_title"], "Texte")


# ---------------------------------------------------------------------------
# v3 : contrôle des rattachements par lignée, diagnostics des liens et des visas
# ---------------------------------------------------------------------------

def art3(aid, etat, cid, num, debut, texte, tms=(), versions=(), liens=(), title="Code de test"):
    tm_xml = ""
    for sid in reversed(tms):
        tm_xml = f'<TM><TITRE_TM id="{sid}">titre</TITRE_TM>{tm_xml}</TM>'
    vers = "".join(f'<VERSION etat="X"><LIEN_ART id="{v}" etat="X"/></VERSION>' for v in versions)
    lks = "".join(f'<LIEN id="{i}" sens="{s}" typelien="{t}">x</LIEN>' for s, t, i in liens)
    return (
        f"<ARTICLE><META><META_COMMUN><ID>{aid}</ID></META_COMMUN><META_SPEC><META_ARTICLE>"
        f"<ETAT>{etat}</ETAT><NUM>{num}</NUM><DATE_DEBUT>{debut}</DATE_DEBUT><DATE_FIN>2999-01-01</DATE_FIN>"
        f'</META_ARTICLE></META_SPEC></META><CONTEXTE><TEXTE cid="{cid}"><TITRE_TXT c_titre_court="{title}"/>'
        f"{tm_xml}</TEXTE></CONTEXTE><VERSIONS>{vers}</VERSIONS>"
        f"<BLOC_TEXTUEL><CONTENU><p>{texte}</p></CONTENU></BLOC_TEXTUEL><LIENS>{lks}</LIENS></ARTICLE>"
    ).encode()


def texte3(cid, etat, nature="CODE", titre="", visas="", liens=()):
    lks = "".join(f'<LIEN id="{i}" sens="{s}" typelien="{t}">x</LIEN>' for s, t, i in liens)
    return (
        f"<TEXTE_VERSION><META><META_COMMUN><ID>{cid}</ID><NATURE>{nature}</NATURE></META_COMMUN><META_SPEC>"
        f"<META_TEXTE_CHRONICLE><CID>{cid}</CID></META_TEXTE_CHRONICLE><META_TEXTE_VERSION>"
        f"<TITRE>{titre}</TITRE><TITREFULL>{titre}</TITREFULL><ETAT>{etat}</ETAT><LIENS>{lks}</LIENS>"
        f"</META_TEXTE_VERSION></META_SPEC></META><VISAS><CONTENU>{visas}</CONTENU></VISAS></TEXTE_VERSION>"
    ).encode()


CODE, DEC = "LEGITEXT_CODE", "JORFTEXT_DEC"
TXT_ACCES = ("Toute personne justifiant de son identite a le droit d'interroger le responsable du traitement "
             "afin d'obtenir la confirmation que des donnees la concernant font l'objet de ce traitement "
             "ainsi que la communication sous une forme accessible des donnees qui la concernent")
TXT_SANTE = ("Les traitements de donnees de sante mis en oeuvre par les organismes publics sont autorises "
             "par decret en Conseil d'Etat pris apres avis motive et publie de la commission nationale "
             "qui verifie la finalite et les garanties appropriees pour les patients")
TXT_PPR = ("Le prefet fixe par arrete la liste des communes concernees par le plan de prevention des risques "
           "naturels et precise les modalites de consultation du public dans chaque commune")
TXT_PPR2 = TXT_PPR + " ainsi que les risques technologiques identifies par l'etat"

ARTS3 = [
    art3("LEGIARTI_X_OLD", "MODIFIE", CODE, "L2", "2000-01-01", TXT_ACCES, (S1,), ("LEGIARTI_X_OLD", "LEGIARTI_X_NEW")),
    art3("LEGIARTI_X_NEW", "VIGUEUR", CODE, "L2", "2019-06-01", TXT_SANTE, (S1,), ("LEGIARTI_X_OLD", "LEGIARTI_X_NEW")),
    art3("LEGIARTI_Y_OLD", "MODIFIE", CODE, "L3", "2001-01-01", TXT_PPR, (S1,), ("LEGIARTI_Y_OLD", "LEGIARTI_Y_NEW")),
    art3("LEGIARTI_Y_NEW", "VIGUEUR", CODE, "L3", "2015-01-01", TXT_PPR2, (S1,), ("LEGIARTI_Y_OLD", "LEGIARTI_Y_NEW")),
    art3("LEGIARTI_Z", "VIGUEUR", CODE, "L4", "2010-01-01", TXT_PPR + " pour les zones de montagne", (S1,), (),
         [("cible", "APPLICATION", "LEGIARTI_D5"), ("cible", "CITATION", "LEGIARTI_D5")]),
    art3("LEGIARTI_Q_OLD", "MODIFIE", CODE, "L5", "2002-01-01", "(Abrogé)", (S1,), ("LEGIARTI_Q_OLD", "LEGIARTI_Q_NEW")),
    art3("LEGIARTI_Q_NEW", "VIGUEUR", CODE, "L5", "2012-01-01", TXT_SANTE + " et les etablissements", (S1,), ("LEGIARTI_Q_OLD", "LEGIARTI_Q_NEW")),
    art3("LEGIARTI_W", "VIGUEUR", CODE, "L9", "2012-01-01", TXT_PPR + " pour le littoral", (S1,)),
    art3("LEGIARTI_D1", "VIGUEUR", DEC, "1", "2010-01-01", "texte", (), (), [("source", "CITATION", "LEGIARTI_X_OLD")], "Décret test"),
    art3("LEGIARTI_D2", "VIGUEUR", DEC, "2", "2020-01-01", "texte", (), (), [("source", "CITATION", "LEGIARTI_X_OLD")], "Décret test"),
    art3("LEGIARTI_D3", "VIGUEUR", DEC, "3", "2008-01-01", "texte", (), (), [("source", "CITATION", "LEGIARTI_Y_OLD")], "Décret test"),
    art3("LEGIARTI_D4", "VIGUEUR", DEC, "4", "2008-01-01", "texte", (), (),
         [("source", "CITATION", "LEGIARTI_X_OLD"), ("source", "CITATION", "LEGIARTI_X_NEW")], "Décret test"),
    art3("LEGIARTI_D5", "VIGUEUR", DEC, "5", "2008-01-01", "texte", (), (), [("source", "CITATION", "LEGIARTI_Z")], "Décret test"),
    art3("LEGIARTI_D6", "VIGUEUR", DEC, "6", "2008-01-01", "texte", (), (), [("source", "CITATION", "LEGIARTI_Q_OLD")], "Décret test"),
]
TEXTES3 = [
    texte3(CODE, "VIGUEUR"),
    texte3(DEC, "VIGUEUR", "DECRET", "Décret n° 1 pris pour l'application de l'article L. 2 du code de test",
           "<p>Vu le code de test, notamment ses articles L. 2, L. 3 et L. 9 ;</p><p>Vu le code civil ;</p>",
           [("source", "TXT_ASSOCIE", "JORFTEXT_AUTRE")]),
]


class TestV3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tar_path = Path(cls.tmp.name) / "mini_v3.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tar:
            for i, data in enumerate(TEXTES3):
                ti = tarfile.TarInfo(f"legi/global/x/T{i}/texte/version/T{i}.xml")
                ti.size = len(data)
                tar.addfile(ti, io.BytesIO(data))
            for i, data in enumerate(ARTS3):
                ti = tarfile.TarInfo(f"legi/global/x/A/article/A{i}.xml")
                ti.size = len(data)
                tar.addfile(ti, io.BytesIO(data))
        cls.tar_path = tar_path
        cls.idx = cl.build_index(tar_path, {S1}, progress_every=0)  # défaut : à risque signalées, comptées
        cls.idx_excl = cl.build_index(tar_path, {S1}, progress_every=0, exclude_risky=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @unittest.skipIf(cl.np is None, "numpy requis pour la similarité des textes")
    def test_similarite(self):
        sim = cl.similarity(cl.text_signature(TXT_ACCES), cl.text_signature(TXT_SANTE))
        self.assertLess(sim, 0.3)
        self.assertGreater(cl.similarity(cl.text_signature(TXT_PPR), cl.text_signature(TXT_PPR2)), 0.6)
        self.assertIsNone(cl.text_signature("(Abrogé)"))

    @unittest.skipIf(cl.np is None, "numpy requis pour la similarité des textes")
    def test_statuts_lignee(self):
        st = self.idx.status_in
        self.assertEqual(st["exact"]["LEGIARTI_X_NEW"], 1)                 # D4 : le lien exact l'emporte
        self.assertEqual(st["lignee_posterieure"]["LEGIARTI_X_NEW"], 1)    # D2 (2020) après X_NEW (2019)
        self.assertEqual(st["lignee_a_risque"]["LEGIARTI_X_NEW"], 1)       # D1 (2010), texte réécrit
        self.assertEqual(st["lignee_meme_contenu"]["LEGIARTI_Y_NEW"], 1)   # D3, simple modification
        self.assertEqual(st["lignee_non_verifiable"]["LEGIARTI_Q_NEW"], 1) # D6, version citée sans texte
        self.assertEqual(st["exact"]["LEGIARTI_Z"], 1)

    @unittest.skipIf(cl.np is None, "numpy requis pour la similarité des textes")
    def test_par_defaut_les_citations_a_risque_sont_signalees_et_comptees(self):
        idx = self.idx
        self.assertFalse(idx.exclude_risky)
        self.assertEqual(idx.lineage_in["LEGIARTI_X_NEW"], 3)
        self.assertEqual(idx.risk_in["LEGIARTI_X_NEW"], 1)
        rows = {r["article_id"]: r for r in idx.article_rows()}
        self.assertEqual((rows["LEGIARTI_X_NEW"]["nb_citations_entrantes"], rows["LEGIARTI_X_NEW"]["nb_citations_a_risque"],
                          rows["LEGIARTI_X_NEW"]["nb_citations_brutes"]), (3, 1, 3))
        st = idx.section_stats()[S1]
        self.assertEqual((st["citations_externes_total"], st["citations_a_risque_total"]), (6, 1))
        self.assertEqual((idx.stats["citations_a_risque"], idx.stats["citations_a_risque_exclues"]), (1, 0))
        self.assertEqual(idx.stats["citations_creditees"], idx.stats["citations_brutes"])
        self.assertEqual(len(idx.risky_rows()), 1)

    @unittest.skipIf(cl.np is None, "numpy requis pour la similarité des textes")
    def test_score_exclut_les_citations_a_risque(self):
        idx = self.idx_excl
        self.assertEqual(idx.lineage_in["LEGIARTI_X_NEW"], 2)
        self.assertEqual(idx.risk_in["LEGIARTI_X_NEW"], 1)
        self.assertEqual(idx.raw_in["LEGIARTI_X_NEW"], 3)
        rows = {r["article_id"]: r for r in idx.article_rows()}
        self.assertEqual((rows["LEGIARTI_X_NEW"]["nb_citations_entrantes"], rows["LEGIARTI_X_NEW"]["nb_citations_a_risque"],
                          rows["LEGIARTI_X_NEW"]["nb_citations_brutes"]), (2, 1, 3))
        st = idx.section_stats()[S1]
        self.assertEqual((st["citations_externes_total"], st["citations_a_risque_total"]), (5, 1))
        self.assertEqual((idx.stats["citations_a_risque"], idx.stats["citations_a_risque_exclues"]), (1, 1))
        risky = idx.risky_rows()
        self.assertEqual(len(risky), 1)
        self.assertEqual((risky[0]["source_id"], risky[0]["version_citee_id"], risky[0]["cible_id"]),
                         ("LEGIARTI_D1", "LEGIARTI_X_OLD", "LEGIARTI_X_NEW"))

    def test_diagnostic_liens(self):
        diag = {(r["niveau"], r["typelien"], r["sens"], r["nature_source"], r["nature_cible"]): r["nb_liens"]
                for r in self.idx.link_diagnostic_rows() if r["etat_source"] in ("actif", "texte")}
        self.assertEqual(diag[("article", "CITATION", "source", "texte:autre", "LEGIARTI")], 7)
        self.assertEqual(diag[("article", "APPLICATION", "cible", "code:L", "LEGIARTI")], 1)
        self.assertEqual(diag[("texte", "TXT_ASSOCIE", "source", "texte:DECRET", "JORFTEXT")], 1)
        rec = {r["typelien"]: r for r in self.idx.reciprocity_rows()}
        self.assertEqual(rec["APPLICATION"]["part_cote_cite_seul"], 1.0)
        self.assertEqual(rec["CITATION"]["paires_des_deux_cotes"], 1)

    def test_visas(self):
        rows, summary = self.idx.visa_relations()
        got = {(r["num"], r["deja_lie_par_un_article"], r["pris_pour_application"]) for r in rows}
        self.assertEqual(got, {("L2", True, True), ("L3", True, True), ("L9", False, True)})
        self.assertEqual(summary["textes_pris_pour_application"], 1)
        self.assertEqual(summary["relations_visas"], 3)
        self.assertEqual(summary["relations_deja_liees_par_un_article"], 2)


# ---------------------------------------------------------------------------
# Index versionné, garde-fous contre l'ancien calcul (renvois sortants)
# ---------------------------------------------------------------------------

class TestIndexEtGardeFous(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_index_sans_meta_refuse(self):
        p = self.d / "ancien.json"
        p.write_text(json.dumps({"S1": {"citations_externes_total": 9, "citations_externes_max": 9}}), encoding="utf-8")
        with patch("sys.stderr"):
            self.assertIsNone(acl.load_centrality_index(p))
        with patch("sys.stderr"), self.assertRaises(ValueError):
            acl.run_audit(self._classif_csv(), index_path=p)

    def test_index_sauvegarde_avec_meta_et_relu(self):
        tar = build_tar(self.d)
        out = self.d / "idx.json"
        acl.compute_centrality(tar, {S0, S1, S2}, save_global_index=out)
        raw = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(raw["_meta"]["format"], acl.INDEX_FORMAT)
        self.assertEqual(raw["_meta"]["sens_liens"], "source")
        self.assertFalse(raw["_meta"]["exclude_risky"])
        idx = acl.load_centrality_index(out)
        self.assertNotIn("_meta", idx)
        self.assertEqual(idx[S1]["citations_externes_total"], 5)
        res = acl.run_audit(self._classif_csv(), index_path=out)
        self.assertEqual(res["mapped_sections"], 3)

    def test_marqueur_base_sqlite(self):
        db_path = self.d / "base.sqlite"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE sections (section_id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO sections VALUES ('S1')")
        conn.commit()
        conn.close()
        self.assertFalse(acl.centrality_db_is_current(db_path))
        n = acl.apply_centrality_to_db(
            {"_meta": {"format": 3}, "S1": {"citations_externes_total": 4, "citations_externes_max": 3,
                                           "citations_internes_total": 1}},
            db_path=db_path,
        )
        self.assertEqual(n, 1)
        self.assertTrue(acl.centrality_db_is_current(db_path))
        self.assertFalse(acl.centrality_db_is_current(self.d / "absente.sqlite"))

    def test_prompt_centralite_inconnue(self):
        kw = dict(code_titre="Code du travail", breadcrumb="Livre I", section_id="S1", nb_articles=1,
                  nature_dominante="Législative", payload="Art. L1 texte", truncated=False,
                  juri_decisions_total=3, empirical_known=True)
        inconnu = prompting.build_user_prompt(citations_externes_total=None, citations_externes_max=None, **kw)
        self.assertIn("centralité LEGI non disponible", inconnu)
        self.assertNotIn("citations externes LEGI", inconnu)
        connu = prompting.build_user_prompt(citations_externes_total=7, citations_externes_max=4, **kw)
        self.assertIn("7 citations externes LEGI (max 4/art.)", connu)

    def test_fusion_micro_sections_centralite_inconnue(self):
        base = {"code_slug": "code_travail", "code_id": "C1", "code_titre": "Code du travail", "depth": 3,
                "nb_articles": 1, "nature_dominante": "Législative (L. — Loi ordinaire)", "truncated": False,
                "articles": [], "base_l_list": [], "base_legislative_summary": "", "juri_decisions_total": 0,
                "juri_admin_count": 0, "juri_judiciaire_count": 0, "juri_constit_count": 0,
                "linter_alerts": [], "ambiguity_score_max": 0}
        entries = [
            dict(base, section_id="S1", title="Sous-section 1", path="Livre I > Chapitre 1 > Sous-section 1",
                 payload="Art. L1 " + "a" * 300, citations_externes_total=None, citations_externes_max=None),
            dict(base, section_id="S2", title="Sous-section 2", path="Livre I > Chapitre 1 > Sous-section 2",
                 payload="Art. L2 " + "b" * 300, citations_externes_total=None, citations_externes_max=None),
        ]
        merged = extractor.merge_small_sibling_sections(entries, max_single_chars=2400, max_merged_chars=8000)
        self.assertEqual(len(merged), 1)
        self.assertIsNone(merged[0]["citations_externes_total"])
        self.assertIsNone(merged[0]["citations_externes_max"])

    def test_signaux_empiriques_ignorent_un_index_perime(self):
        (self.d / "db").mkdir()
        (self.d / "db" / "legi_centrality_index.json").write_text(
            json.dumps({"S1": {"citations_externes_total": 9, "citations_externes_max": 9}}), encoding="utf-8")
        (self.d / "db" / "judilibre_sections_cache.json").write_text(
            json.dumps({"sections": {"S1": {"total": 2}}}), encoding="utf-8")
        with patch.object(orchestrator, "PROJECT_ROOT", self.d), patch("sys.stderr"):
            signals, has_any, cent_known = orchestrator._load_empirical_signals(db_path=self.d / "absente.sqlite")
        self.assertTrue(has_any)
        self.assertFalse(cent_known)
        self.assertIsNone(signals["S1"]["citations_externes_total"])
        self.assertEqual(signals["S1"]["juri_judiciaire_count"], 2)

    def _classif_csv(self) -> Path:
        p = self.d / "classif.csv"
        p.write_text("section_id,categorie,vehicule_juridique,title\n"
                     f"{S0},A_CONSERVER,Loi,t0\n{S1},A_SUPPRIMER,Loi,t1\n{S2},A_CONSERVER,Loi,t2\n",
                     encoding="utf-8")
        return p


if __name__ == "__main__":
    unittest.main(verbosity=2)
