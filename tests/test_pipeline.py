"""Tests unitaires et d'intégration end-to-end pour legi-milei v2."""
from __future__ import annotations
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pipeline import codes as _codes
from pipeline import db, diff_v1, extractor, orchestrator, planner, prompting, reporting, requalify
from scripts import audit_coherence, audit_jurisprudence, build_linter_dashboard, legi_advanced_audit, legi_axioms_analyzer, legi_linter, legi_logic_auditor, prove_code_travail, prove_french_law
from pipeline.config import resolve_model
from pipeline.providers.base import BatchItem, BatchJobInfo, LLMResponse, extract_json
from pipeline.providers.claude import ClaudeProvider
from pipeline.providers.gemini import GeminiProvider


def _make_fake_legi_tree(root: Path, code_id: str) -> None:
    """Crée un mini snapshot LEGI XML réaliste (section feuille, section mixte, coquille morte)."""
    digits = code_id.replace("LEGITEXT", "")
    parts = [digits[i : i + 2] for i in range(0, 10, 2)]
    base = root / "TEXT" / Path(*parts) / code_id

    # struct
    struct_dir = base / "texte" / "struct"
    struct_dir.mkdir(parents=True, exist_ok=True)
    (struct_dir / f"{code_id}.xml").write_text(
        '<TEXTE><STRUCT><LIEN_SECTION_TA id="LEGISCTA0000000001" etat="VIGUEUR">Livre I</LIEN_SECTION_TA></STRUCT></TEXTE>',
        encoding="utf-8",
    )

    def write_scta(sid: str, content: str):
        d = sid.replace("LEGISCTA", "")
        p = base / "section_ta" / "LEGI" / "SCTA" / Path(*[d[i : i + 2] for i in range(0, 10, 2)]) / f"{sid}.xml"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    def write_art(aid: str, num: str, text: str, etat: str = "VIGUEUR"):
        d = aid.replace("LEGIARTI", "")
        p = base / "article" / "LEGI" / "ARTI" / Path(*[d[i : i + 2] for i in range(0, 10, 2)]) / f"{aid}.xml"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            f"<ARTICLE><NUM>{num}</NUM><ETAT>{etat}</ETAT><DATE_DEBUT>2020-01-01</DATE_DEBUT>"
            f"<CONTENU><p>{text}</p></CONTENU></ARTICLE>",
            encoding="utf-8",
        )

    # Section parente AVEC article introductif direct + 2 sous-sections (dont une coquille morte)
    write_scta(
        "LEGISCTA0000000001",
        "<SECTION_TA><TITRE_TA>Livre I</TITRE_TA>"
        '<LIEN_ART id="LEGIARTI0000000001" etat="VIGUEUR" num="L. 111-1"/>'
        '<LIEN_SECTION_TA id="LEGISCTA0000000002" etat="VIGUEUR">Chapitre 1 : Agrément</LIEN_SECTION_TA>'
        '<LIEN_SECTION_TA id="LEGISCTA0000000003" etat="VIGUEUR">Chapitre 2 : Coquille morte</LIEN_SECTION_TA>'
        "</SECTION_TA>",
    )
    write_scta(
        "LEGISCTA0000000002",
        "<SECTION_TA><TITRE_TA>Chapitre 1 : Agrément</TITRE_TA>"
        '<LIEN_ART id="LEGIARTI0000000002" etat="VIGUEUR" num="R. 111-1"/>'
        '<LIEN_ART id="LEGIARTI0000000003" etat="ABROGE" num="R. 111-2"/>'
        "</SECTION_TA>",
    )
    write_scta(
        "LEGISCTA0000000003",
        "<SECTION_TA><TITRE_TA>Chapitre 2 : Coquille morte</TITRE_TA>"
        '<LIEN_ART id="LEGIARTI0000000004" etat="ABROGE" num="R. 112-1"/>'
        "</SECTION_TA>",
    )
    write_art("LEGIARTI0000000001", "L. 111-1", "Disposition législative introductive fondamentale.")
    write_art("LEGIARTI0000000002", "R. 111-1", "Un agrément préfectoral est requis avant toute ouverture.")
    write_art("LEGIARTI0000000003", "R. 111-2", "Ancien article abrogé.", etat="ABROGE")
    write_art("LEGIARTI0000000004", "R. 112-1", "Autre article abrogé.", etat="ABROGE")


class TestLegiMileiV2(unittest.TestCase):
    def test_waves_cover_all_69_v1_codes(self):
        v1 = _codes.load_v1_summary()
        wave_slugs = set(_codes.active_slugs())
        self.assertEqual(len(v1), 69)
        self.assertEqual(set(v1.keys()), wave_slugs)

    def test_cost_calculation_batch_and_cache(self):
        sonnet = resolve_model("claude-sonnet")
        # 1M dyn in ($2), 1M cache read ($0.10), 1M out ($10), Batch 50% off -> (2 + 0.1 + 10) * 0.5 = $6.05
        cost = sonnet.compute_cost(
            tokens_in=1_000_000,
            tokens_out=1_000_000,
            cache_read_tokens=1_000_000,
            cache_write_tokens=0,
            is_batch=True,
        )
        self.assertAlmostEqual(cost, 6.05, places=4)

        haiku = resolve_model("claude-haiku")
        # 1M dyn in ($0.10), 1M out ($0.50), Batch -> $0.30
        self.assertAlmostEqual(haiku.compute_cost(1_000_000, 1_000_000, is_batch=True), 0.30, places=4)

    def test_extractor_nature_and_truncation(self):
        self.assertEqual(extractor.detect_article_nature("L. 123-1"), "L")
        self.assertEqual(extractor.detect_article_nature("LO. 111-3"), "LO")
        self.assertEqual(extractor.detect_article_nature("R. 412-5"), "R")
        self.assertEqual(extractor.detect_article_nature("D. 211-1"), "D")

        # Bug v1 corrigé : une section de seulement 3 articles géants DOIT être tronquée proprement
        huge_arts = [
            extractor.Article(f"A{i}", f"L. {i}", "VIGUEUR", "2020-01-01", "", "x" * 15_000)
            for i in range(3)
        ]
        sec = extractor.Section("S1", "Test", "P", "C", "Code", 1, articles=huge_arts)
        payload, truncated = extractor.build_section_payload(sec, max_chars=20_000, max_article_chars=12_000)
        self.assertTrue(truncated)
        self.assertLessEqual(len(payload), 21_000)

    def test_validate_classification_and_json_extract(self):
        raw = """```json
        {
          "categorie": "A_SUPPRIMER",
          "confiance": 91,
          "action_recommandee": "ABROGER",
          "vehicule_juridique": "LOI_PUIS_DECRET",
          "scores": {"necessite_ordre_public": 1, "fardeau_bureaucratique": 5, "substituabilite": 5},
          "drapeaux": ["DECRET_APPLICATION", "ABROGE", "RENTE_CORPORATISTE"],
          "articles_cles": ["R. 111-1"],
          "alternative": "droit commun",
          "justification": "Formalité inutile."
        }
        ```"""
        parsed = extract_json(raw)
        ok, norm, err = prompting.validate_classification(parsed)
        self.assertTrue(ok, err)
        # Le drapeau ABROGE ne doit plus passer la validation
        self.assertNotIn("ABROGE", norm["drapeaux"])
        self.assertIn("DECRET_APPLICATION", norm["drapeaux"])
        self.assertEqual(norm["vehicule_juridique"], "LOI_PUIS_DECRET")

    def test_claude_and_gemini_batch_parsers(self):
        sample_json = json.dumps({
            "categorie": "FACULTATIF",
            "confiance": 80,
            "action_recommandee": "SIMPLIFIER_REDACTION",
            "vehicule_juridique": "LOI_ORDINAIRE",
            "scores": {"necessite_ordre_public": 3, "fardeau_bureaucratique": 4, "substituabilite": 3},
            "drapeaux": ["REGALIEN"],
            "articles_cles": ["L. 111-1"],
            "alternative": "simplification",
            "justification": "Trop détaillé.",
        })
        # Claude JSONL
        cp = ClaudeProvider(resolve_model("claude-sonnet"), api_key="test")
        c_line = json.dumps({
            "custom_id": "LEGISCTA0000000001",
            "result": {
                "type": "succeeded",
                "message": {
                    "model": "claude-sonnet-5-5",
                    "content": [{"type": "text", "text": sample_json}],
                    "usage": {
                        "input_tokens": 500,
                        "output_tokens": 200,
                        "cache_read_input_tokens": 1500,
                        "cache_creation_input_tokens": 0,
                    },
                },
            },
        })
        c_res = cp.parse_batch_jsonl(c_line)
        self.assertEqual(len(c_res), 1)
        self.assertTrue(c_res[0].ok)
        self.assertEqual(c_res[0].cache_read_tokens, 1500)
        self.assertGreater(c_res[0].cost_usd, 0.0)

        # Gemini JSONL
        gp = GeminiProvider(resolve_model("gemini-flash"), api_key="test")
        g_line = json.dumps({
            "key": "LEGISCTA0000000001",
            "response": {
                "candidates": [{"content": {"parts": [{"text": sample_json}]}}],
                "usageMetadata": {
                    "promptTokenCount": 2000,
                    "cachedContentTokenCount": 1400,
                    "candidatesTokenCount": 200,
                },
            },
        })
        g_res = gp.parse_batch_jsonl(g_line)
        self.assertEqual(len(g_res), 1)
        self.assertTrue(g_res[0].ok)
        self.assertEqual(g_res[0].tokens_in, 600)
        self.assertEqual(g_res[0].cache_read_tokens, 1400)

    def test_end_to_end_pipeline_pass1_pass2_diff_and_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            legi_root = tmp_path / "legi"
            db_path = tmp_path / "test.sqlite"
            code_id = "LEGITEXT000006070721"  # code_civil
            _make_fake_legi_tree(legi_root, code_id)

            # Cartographier sur le mini snapshot (vérifie le fix non-feuille + filtre VIGUEUR)
            orig_csv = _codes.CODES["code_civil"]["leaves_csv"]
            tmp_csv = tmp_path / "leaves_code_civil.csv"
            _codes.CODES["code_civil"]["leaves_csv"] = tmp_csv
            try:
                extractor.cartograph_code("code_civil", extracted_root=legi_root)
                rows = _codes.load_leaf_rows("code_civil")
                ids = {r["id"] for r in rows}
                # LEGISCTA0000000001 (parent avec article L. 111-1) + LEGISCTA0000000002 (feuille R. 111-1)
                self.assertEqual(ids, {"LEGISCTA0000000001", "LEGISCTA0000000002"})

                # Ajouter aussi la coquille morte pour vérifier qu'elle est ignorée à 0$
                with tmp_csv.open("a", encoding="utf-8", newline="") as f:
                    csv.writer(f).writerow(["LEGISCTA0000000003", 2, 1, "Livre I > Chapitre 2", "Chapitre 2"])

                # Mock provider pour Passe 1 Batch + Collecte + Passe 2 Escalade
                class FakeProvider:
                    def __init__(self, spec):
                        self.spec = spec
                        self.stored: dict[str, list[BatchItem]] = {}

                    def submit_batch(self, items, *, display_name, **kw):
                        bid = f"batch_{display_name}"
                        self.stored[bid] = items
                        return BatchJobInfo(bid, self.spec.provider, self.spec.model_id, "ended", len(items), len(items), 0)

                    def get_batch_status(self, external_batch_id):
                        n = len(self.stored[external_batch_id])
                        return BatchJobInfo(external_batch_id, self.spec.provider, self.spec.model_id, "ended", n, n, 0)

                    def collect_batch_results(self, external_batch_id):
                        out = []
                        for it in self.stored[external_batch_id]:
                            is_p2 = "pass2" in external_batch_id
                            cat = "INDISPENSABLE" if it.custom_id.endswith("1") else "A_SUPPRIMER"
                            conf = 92 if is_p2 else 60  # conf basse en P1 -> déclenche escalade P2
                            parsed = {
                                "categorie": cat,
                                "confiance": conf,
                                "action_recommandee": "CONSERVER" if cat == "INDISPENSABLE" else "ABROGER",
                                "vehicule_juridique": "AUCUN" if cat == "INDISPENSABLE" else "LOI_PUIS_DECRET",
                                "scores": {"necessite_ordre_public": 5 if cat == "INDISPENSABLE" else 1, "fardeau_bureaucratique": 1 if cat == "INDISPENSABLE" else 5, "substituabilite": 1 if cat == "INDISPENSABLE" else 5},
                                "drapeaux": ["CONST"] if cat == "INDISPENSABLE" else ["DECRET_APPLICATION"],
                                "articles_cles": ["L. 111-1"] if cat == "INDISPENSABLE" else ["R. 111-1"],
                                "alternative": "aucune" if cat == "INDISPENSABLE" else "droit commun",
                                "justification": "Analyse juridique complète.",
                            }
                            out.append(
                                LLMResponse(
                                    ok=True,
                                    custom_id=it.custom_id,
                                    model_used=self.spec.model_id,
                                    raw_content=json.dumps(parsed),
                                    parsed=parsed,
                                    tokens_in=300,
                                    tokens_out=180,
                                    cache_read_tokens=1500,
                                    cost_usd=self.spec.compute_cost(300, 180, 1500, 0, is_batch=True),
                                )
                            )
                        return out

                fake_instances: dict[str, FakeProvider] = {}

                def fake_factory(spec):
                    if spec.model_id not in fake_instances:
                        fake_instances[spec.model_id] = FakeProvider(spec)
                    return fake_instances[spec.model_id]

                with patch.object(orchestrator, "make_provider", side_effect=fake_factory):
                    sub1 = orchestrator.submit_batch_for_slugs(
                        ["code_civil"], model_name="claude-haiku", max_budget_usd=5.0, extracted_root=legi_root, db_path=db_path
                    )
                    self.assertEqual(sub1["selected_sections"], 2)
                    self.assertEqual(sub1["empty_shells"], 1)

                    col1 = orchestrator.collect_batches(db_path=db_path)
                    self.assertEqual(col1[0]["ingested"], 2)

                    # Escalade Passe 2 sur Sonnet
                    esc = orchestrator.submit_pass2_escalation(
                        model_name="claude-sonnet", max_budget_usd=10.0, confidence_threshold=78, db_path=db_path
                    )
                    self.assertEqual(esc["selected_sections"], 2)
                    col2 = orchestrator.collect_batches(db_path=db_path)
                    self.assertEqual(col2[0]["ingested"], 2)

                # effective_classifications doit privilégier la Passe 2 (confiance 92)
                eff = db.effective_classifications(db_path=db_path)
                self.assertEqual(len(eff), 2)
                self.assertTrue(all(r["pass_num"] == 2 and r["confiance"] == 92 for r in eff))

                # Comparaison v1 factice
                v1_csv = tmp_path / "v1.csv"
                with v1_csv.open("w", encoding="utf-8", newline="") as f:
                    w = csv.writer(f)
                    w.writerow(["section_id", "categorie", "confiance", "drapeaux"])
                    w.writerow(["LEGISCTA0000000001", "A_SUPPRIMER", "5", '["ABROGE"]'])
                    w.writerow(["LEGISCTA0000000002", "A_SUPPRIMER", "95", "[]"])
                d = diff_v1.compare_v1_vs_v2(db_path=db_path, v1_csv=v1_csv)
                self.assertEqual(d["matched_sections"], 2)
                self.assertEqual(d["v1_abroge_hallucinations"], 1)
                self.assertEqual(len(d["major_flips"]), 1)

                # Vérifier que la détection de dépendance législative repère R. 111-1 -> L. 111-1
                dep = extractor.detect_statutory_dependency(
                    code_legitext_id=code_id,
                    title="Chapitre 1 : Agrément",
                    path="Partie réglementaire > Chapitre 1",
                    payload_text="Article R. 111-1\nUn agrément préfectoral est requis.",
                    nature_dominante="Réglementaire (R. — Décret en Conseil d'État)",
                    extracted_root=legi_root,
                )
                self.assertTrue(dep["is_implementing_decree"])
                self.assertIn("L. 111-1", dep["linked_l_articles"])

                # Vérifier la requalification rétroactive d'un ancien DECRET_CE -> LOI_PUIS_DECRET
                with db.connect(db_path) as conn:
                    conn.execute(
                        "UPDATE classifications SET vehicule_juridique='DECRET_CE', drapeaux_json='[\"DECRET_POSSIBLE\"]' "
                        "WHERE section_id='LEGISCTA0000000002'"
                    )
                req_res = requalify.requalify_database(code_slug="code_civil", extracted_root=legi_root, db_path=db_path)
                self.assertGreaterEqual(req_res["updated"], 1)
                eff_after = {r["section_id"]: r for r in db.effective_classifications(db_path=db_path)}
                self.assertEqual(eff_after["LEGISCTA0000000002"]["vehicule_juridique"], "LOI_PUIS_DECRET")
                self.assertIn("DECRET_APPLICATION", json.loads(eff_after["LEGISCTA0000000002"]["drapeaux_json"]))

                # Rapports CSV + HTML + PDF + audit indépendant
                csv_out = reporting.export_csv(tmp_path / "out.csv", db_path=db_path)
                aud = audit_coherence.audit_csv(csv_out)
                self.assertTrue(aud["ok"], f"Audit failed: {aud}")
                html_out = reporting.build_html_dashboard(tmp_path / "dash.html", db_path=db_path)
                pdf_out = reporting.build_pdf_report("code_civil", out_path=tmp_path / "civil.pdf", db_path=db_path)
                self.assertTrue(csv_out.exists() and csv_out.stat().st_size > 100)
                self.assertTrue(html_out.exists() and "LEGISCTA0000000001" in html_out.read_text(encoding="utf-8"))
                self.assertTrue(pdf_out.exists() and pdf_out.stat().st_size > 1000)
            finally:
                _codes.CODES["code_civil"]["leaves_csv"] = orig_csv

    def test_jurisprudence_citation_extractor_and_db_enrichment(self):
        valid_by_code = {
            "code_urbanisme": {
                "L600-1-2": ["LEGISCTA000001"],
                "R421-14": ["LEGISCTA000002"],
            },
            "code_impots": {
                "150-0BTER": ["LEGISCTA000003"],
                "209": ["LEGISCTA000004"],
                "2": ["LEGISCTA000005"],
            },
            "code_commerce": {
                "L442-1": ["LEGISCTA000006"],
            },
        }
        pat, aliases = audit_jurisprudence.build_code_alias_matcher(set(valid_by_code.keys()))
        lien_pat = audit_jurisprudence.build_lien_matcher(aliases)

        text = audit_jurisprudence.strip_accents_lower(
            "Vu le code de l'urbanisme, notamment ses articles L. 600-1-2 et R. 421-14 ; "
            "Considérant qu'en vertu de l'article 150-0 B ter, I, 2° du code général des impôts "
            "dans sa rédaction issue de la loi n° 2020-1721, l'article 209 du CGI s'applique. "
            "L'article 2 est hors sujet ici. Aux termes de l'article L. 442-1 du code de commerce."
        )
        hits = audit_jurisprudence.extract_citations_from_text(
            text, pat, aliases, valid_by_code
        )
        self.assertIn(("code_urbanisme", "L600-1-2"), hits)
        self.assertIn(("code_urbanisme", "R421-14"), hits)
        self.assertIn(("code_impots", "150-0BTER"), hits)
        self.assertIn(("code_impots", "209"), hits)
        self.assertIn(("code_commerce", "L442-1"), hits)
        # Ne doit pas confondre "2°" ou "L'article 2 est hors sujet. Aux termes de..." avec l'art. 2 du CGI
        self.assertNotIn(("code_impots", "2"), hits)

        # Vérifie aussi le parsing dédié des balises <LIEN> DILA
        lien_hits = audit_jurisprudence.extract_citations_from_text(
            "", pat, aliases, valid_by_code, lien_texts=["code de commerce l442-1", "cgi 209"], lien_pattern=lien_pat
        )
        self.assertEqual(lien_hits, {("code_commerce", "L442-1"), ("code_impots", "209")})

        # Vérifie l'extraction d'articles et la construction de requêtes exactes Judilibre
        arts = audit_jurisprudence.extract_section_article_nums(
            "Article L442-1 (en vigueur depuis 2020-01-01)\nTexte.\nArticle L442-2 (en vigueur)\nTexte.\nArticle Annexe 1-3 (en vigueur)\n"
        )
        self.assertEqual(arts, ["L. 442-1", "L. 442-2"])
        qs = audit_jurisprudence.build_judilibre_queries("Code de commerce", arts)
        self.assertEqual(qs, ['("L. 442-1" | "L. 442-2") + "Code de commerce"'])
        qs_cgi = audit_jurisprudence.build_judilibre_queries("Code général des impôts", ["209"])
        self.assertEqual(qs_cgi, ['("article 209" | "articles 209") + ("code général des impôts" | "CGI")'])

        # Vérifie l'injection V3.2 des signaux empiriques dans le prompt utilisateur
        up = prompting.build_user_prompt(
            code_titre="Code de commerce",
            breadcrumb="Livre IV > Titre IV",
            section_id="LEGISCTA000001",
            nb_articles=2,
            nature_dominante="Législative (L.)",
            payload="Article L. 442-1...",
            truncated=False,
            citations_externes_total=12,
            citations_externes_max=7,
            juri_decisions_total=1966,
            juri_admin_count=10,
            juri_judiciaire_count=1954,
            juri_constit_count=2,
            empirical_known=True,
            previous_verdict="A_SUPPRIMER (90%)",
        )
        self.assertIn("12 citations externes LEGI", up)
        self.assertIn("1966 décisions récentes", up)
        self.assertIn("Conseil constitutionnel/QPC : 2", up)
        self.assertIn("RELECTURE CHIRURGICALE PASSE 2", up)

    def test_legi_static_linter_rules_and_zero_false_positives(self):
        alive = {
            "code_commerce": {"L100-1", "R100-2", "L200-1", "L300-1", "L300-2", "L400-1", "L500-1"},
        }
        dead = {
            "code_commerce": {"L100-99": ("ABROGE", "2018-01-01")},
        }
        arts = [
            # 1) Décret zombie R100-2 -> L100-99 abrogé
            {"code_slug": "code_commerce", "art_id": "A1", "num": "R100-2", "norm_num": "R100-2", "date_debut": "2010-01-01",
             "text": "Les modalités prévues à l'article L. 100-99 du présent code sont fixées par arrêté.", "paragraphs": []},
            # 2) Renvoi historique légitime vers L100-99 (ne doit PAS être levé)
            {"code_slug": "code_commerce", "art_id": "A2", "num": "L100-1", "norm_num": "L100-1", "date_debut": "2019-01-01",
             "text": "Les contrats conclus sous l'ancien article L. 100-99 dans sa rédaction antérieure au 1er janvier 2018 restent valables.", "paragraphs": []},
            # 3) Institution disparue (TGI + ANPE) + mot doublé ("de de") + guillemet non fermé + trou de seuil (< 50 et > 50)
            {"code_slug": "code_commerce", "art_id": "A3", "num": "L200-1", "norm_num": "L200-1", "date_debut": "2010-01-01",
             "text": "Le tribunal de grande instance saisit l'ANPE de de « cette affaire pour les entreprises de effectif inférieur à 50 salariés ou supérieur à 50 salariés.",
             "paragraphs": ["I. - Premier bloc.", "III. - Troisième bloc sans II."]},
            # 4) Vrais francs français vs jours francs (pas de faux positif) + auto-renvoi
            {"code_slug": "code_commerce", "art_id": "A5", "num": "L300-1", "norm_num": "L300-1", "date_debut": "2000-01-01",
             "text": "L'amende est fixée à 50 000 francs selon l'article L. 300-1 du présent code.", "paragraphs": []},
            {"code_slug": "code_commerce", "art_id": "A6", "num": "L300-2", "norm_num": "L300-2", "date_debut": "2022-01-01",
             "text": "Le délai est de 15 jours francs et la somme est de 10 000 francs CFP en Polynésie française.", "paragraphs": []},
            # 5) Article censuré par QPC toujours VIGUEUR (date_debut < date_dec)
            {"code_slug": "code_commerce", "art_id": "A7", "num": "L500-1", "norm_num": "L500-1", "date_debut": "2012-01-01",
             "text": "I.-Disposition censurée non mise à jour. II.-(Abrogé).", "paragraphs": []},
            # 6) Renvoi cassé vers subdivision abrogée (II de L500-1) + subdivision inexistante (5° de L300-2)
            #    + faux positif "du même code" après un autre code (doit être ignoré)
            {"code_slug": "code_commerce", "art_id": "A8", "num": "L400-1", "norm_num": "L400-1", "date_debut": "2023-01-01",
             "text": "En application du II de l'article L. 500-1 et du 5° de l'article L. 300-2 du présent code, ou du 3° de l'article L. 100-1 du même code.", "paragraphs": []},
        ]
        censures = [{
            "dec_id": "CONSTEXT001", "dec_num": "2020-850 QPC", "date_dec": "2020-07-10",
            "code_slug": "code_commerce", "art_num_raw": "L. 500-1", "art_norm": "L500-1",
            "sentence": "L'article L. 500-1 du code de commerce est déclaré contraire à la Constitution.",
        }]
        res = legi_linter.analyze_articles_in_memory(
            alive_nums=alive, dead_nums=dead, vigueur_articles=arts, constit_censures=censures
        )
        s = res["summary"]
        self.assertEqual(s["dangling_ref_abroge"], 1)          # A1 uniquement
        self.assertEqual(s["orphan_decrees"], 1)               # R100-2 -> L100-99
        self.assertEqual(s["dangling_subdiv_abroge"], 1)       # L400-1 -> II de L500-1 (Abrogé)
        self.assertEqual(s["dangling_subdiv_missing"], 1)      # L400-1 -> 5° de L300-2 (pas "du même code"!)
        self.assertEqual(s["self_references"], 1)              # L300-1 -> L300-1
        self.assertEqual(s["defunct_institutions"], 2)         # TGI + ANPE
        self.assertEqual(s["anachronism_francs"], 1)           # A5 uniquement (pas A6!)
        self.assertEqual(s["held_unconstitutional_qpc"], 1)    # L500-1 censuré 2020
        self.assertEqual(s["numbering_faults"], 1)             # I.- -> III.- sans II.-
        self.assertEqual(s["wording_dup_words"], 1)            # "de de"
        self.assertEqual(s["wording_unbalanced_guillemets"], 1)
        self.assertEqual(s["wording_threshold_gaps"], 1)       # < 50 et > 50 sans égal

    def test_sympy_formal_unsat_verifier(self):
        # Contradiction d'intervalles : delai <= 30 ET delai >= 60 -> UNSAT
        p1 = legi_logic_auditor.verify_formal_unsat(["delai_jours <= 30", "delai_jours >= 60"])
        self.assertTrue(p1["is_unsat"])
        # Décret compatible avec plafond légal : delai <= 60 ET delai == 30 -> SAT (pas un bug !)
        p2 = legi_logic_auditor.verify_formal_unsat(["delai_jours <= 60", "delai_jours == 30"])
        self.assertFalse(p2["is_unsat"])
        # Chiffres contradictoires : amende == 30000 ET amende == 300000 -> UNSAT
        p3 = legi_logic_auditor.verify_formal_unsat(["amende_euros == 30000", "amende_euros == 300000"])
        self.assertTrue(p3["is_unsat"])
        # Contradiction déontique booléenne : obligatoire ET ~obligatoire -> UNSAT
        p4 = legi_logic_auditor.verify_formal_unsat([], ["obligatoire", "~obligatoire"])
        self.assertTrue(p4["is_unsat"])

    def test_axioms_three_axes_and_zero_false_positives(self):
        arts = [
            # Axiome racine + définition de "producteur" dans code_consommation (cité par plusieurs articles)
            {"code_slug": "code_consommation", "art_id": "AX1", "num": "L111-1", "norm_num": "L111-1",
             "date_debut": "2020-01-01", "section_path": "Dispositions préliminaires > Principes généraux",
             "text": "Toute personne a droit à une information loyale. Au sens du présent code, on entend par : 1° Producteur : le fabricant d'un bien destiné au consommateur final ou son importateur dans l'Union européenne.",
             "paragraphs": [
                 "Toute personne a droit à une information loyale. Au sens du présent code, on entend par :",
                 "1° Producteur : le fabricant d'un bien destiné au consommateur final ou son importateur dans l'Union européenne.",
             ]},
            # Définition divergente de "producteur" dans code_energie
            {"code_slug": "code_energie", "art_id": "AX2", "num": "R314-1", "norm_num": "R314-1",
             "date_debut": "2021-01-01", "section_path": "Livre III",
             "text": "Au sens du présent chapitre, on entend par : 1° \"Producteur\" : l'exploitant d'une centrale de production électrique raccordée au réseau public de distribution.",
             "paragraphs": [
                 "Au sens du présent chapitre, on entend par :",
                 "1° \"Producteur\" : l'exploitant d'une centrale de production électrique raccordée au réseau public de distribution.",
             ]},
            # Axe 1 : Usine à contentieux (très flou + fortement jugé)
            {"code_slug": "code_ceseda", "art_id": "AX3", "num": "L612-2", "norm_num": "L612-2",
             "date_debut": "2021-01-01", "section_path": "Livre VI",
             "text": "Sous réserve des conventions internationales et sans préjudice d'un motif légitime, l'autorité peut refuser le délai raisonnable lorsque le comportement constitue une menace grave pour l'ordre public ou une demande manifestement infondée.",
             "paragraphs": []},
            # Axe 3 C1 : Incompétence négative (vrai cas) vs clause balai d'application (exclu)
            {"code_slug": "code_environnement", "art_id": "AX4", "num": "L222-1", "norm_num": "L222-1",
             "date_debut": "2019-01-01", "section_path": "Livre II",
             "text": "Pour chaque période quinquennale, un plafond national des émissions de gaz à effet de serre est fixé par décret.",
             "paragraphs": []},
            {"code_slug": "code_environnement", "art_id": "AX5", "num": "L222-9", "norm_num": "L222-9",
             "date_debut": "2019-01-01", "section_path": "Livre II",
             "text": "Les modalités d'application du présent chapitre sont fixées par décret en Conseil d'Etat.",
             "paragraphs": []},
            # Axe 3 C2 : Sanction automatique punitive (vrai cas) vs déchéance du terme civil (exclu)
            {"code_slug": "code_cgct", "art_id": "AX6", "num": "L2122-16", "norm_num": "L2122-16",
             "date_debut": "2015-01-01", "section_path": "Livre II",
             "text": "La révocation emporte de plein droit l'inéligibilité aux fonctions de maire pendant une durée d'un an.",
             "paragraphs": []},
            {"code_slug": "code_commerce", "art_id": "AX7", "num": "L511-15", "norm_num": "L511-15",
             "date_debut": "2000-01-01", "section_path": "Livre V",
             "text": "Le refus d'acceptation entraîne de plein droit la déchéance du terme aux frais du tiré.",
             "paragraphs": []},
            # Axe 3 C3 & C4 : Décret D594-5 dérogeant à L594-3 (sans habilitation) + dérogation à l'axiome L111-1
            {"code_slug": "code_environnement", "art_id": "AX8", "num": "L594-3", "norm_num": "L594-3",
             "date_debut": "2016-01-01", "section_path": "Livre V",
             "text": "Les actifs dédiés au démantèlement des installations nucléaires ne peuvent être affectés à aucune autre fin.",
             "paragraphs": []},
            {"code_slug": "code_environnement", "art_id": "AX9", "num": "D594-5", "norm_num": "D594-5",
             "date_debut": "2020-01-01", "section_path": "Livre V",
             "text": "Nonobstant les dispositions de l'article L. 594-3 du présent code, l'exploitant peut retirer des actifs.",
             "paragraphs": []},
            {"code_slug": "code_consommation", "art_id": "AX10", "num": "L111-9", "norm_num": "L111-9",
             "date_debut": "2022-01-01", "section_path": "Livre I",
             "text": "Par dérogation à l'article L. 111-1 du présent code, certains contrats spéciaux sont dispensés d'information.",
             "paragraphs": []},
        ]
        juri = {"code_ceseda": {"L612-2": {"admin": 50, "cass": 0, "constit": 2}}}
        res = legi_axioms_analyzer.analyze_axioms_in_memory(vigueur_articles=arts, juri_by_code=juri)
        s = res["summary"]
        self.assertEqual(s["axe1_litigation_factories"], 1)           # CESEDA L612-2
        self.assertEqual(s["axe2_polymorphic_concepts"], 1)           # "producteur" (conso vs energie)
        self.assertEqual(s["axe3_c1_incompetence_negative"], 1)       # L222-1 uniquement (pas L222-9!)
        self.assertEqual(s["axe3_c2_sanctions_automatiques"], 1)      # CGCT L2122-16 (pas L511-15!)
        self.assertEqual(s["axe3_c3_derog_reglementaire_loi"], 1)     # D594-5 -> L594-3
        self.assertGreaterEqual(s["axe3_c4_erosion_axiomes_edges"], 1)  # L111-9 -> L111-1

    def test_code_travail_formal_proofs_sympy(self):
        res = prove_code_travail.run_all_formal_proofs(cache_path=Path("__nonexistent__"))
        self.assertEqual(res["proofs_total"], 6)
        self.assertEqual(res["proofs_verified"], 6)
        self.assertIn("theorem l1235_3_cumul_unsat_2ans", res["lean4_source"])
        self.assertIn("theorem l1221_25_prevenance_4mois_unsat", res["lean4_source"])
        self.assertIn("theorem l1244_3_1_carence_non_monotone", res["lean4_source"])

        res_all = prove_french_law.run_all_domain_proofs(cache_path=Path("__nonexistent__"))
        self.assertEqual(res_all["codes_count"], 11)
        self.assertEqual(res_all["proofs_total"], 16)
        self.assertEqual(res_all["proofs_verified"], 16)
        self.assertIn("theorem urbanisme_r421_14_vs_17_gap_20m2", res_all["lean4_source"])
        self.assertIn("theorem conso_l221_20_vs_21_unsat", res_all["lean4_source"])
        self.assertIn("theorem cgi_219_falaise_is_pme", res_all["lean4_source"])
        self.assertIn("theorem penal_132_9_gap_delit_1an", res_all["lean4_source"])
        self.assertIn("theorem electoral_l264_municipales_blocage", res_all["lean4_source"])
        self.assertIn("theorem sante_r6152_942_gap_6mois", res_all["lean4_source"])
        self.assertIn("theorem cgct_indemnite_elus_gap_100eur", res_all["lean4_source"])
        self.assertIn("theorem transports_r3211_27_gap_12tonnes", res_all["lean4_source"])

    def test_advanced_audit_cycles_deadcode_upcoming_blame(self):
        arts = [
            # Cycle strict de définitions A <-> B
            {"code_slug": "code_environnement", "art_id": "C1", "num": "R214-1", "norm_num": "R214-1",
             "date_debut": "2020-01-01",
             "text": "Pour un ouvrage au sens de l'article R. 562-1 du présent code, la protection est calculée.",
             "paragraphs": []},
            {"code_slug": "code_environnement", "art_id": "C2", "num": "R562-1", "norm_num": "R562-1",
             "date_debut": "2020-01-01",
             "text": "Le périmètre tient compte de la protection au sens de l'article R. 214-1 du présent code.",
             "paragraphs": []},
            # Dead code législatif (expérimentation expirée)
            {"code_slug": "code_commerce", "art_id": "D1", "num": "L410-6", "norm_num": "L410-6",
             "date_debut": "2026-01-01",
             "text": "A titre expérimental et pour une durée de cinq ans à compter du 1er juillet 2017, un bouclier qualité prix est instauré.",
             "paragraphs": []},
            # Article VIGUEUR qui cite un ABROGE_DIFF futur (bombe à retardement)
            {"code_slug": "code_travail", "art_id": "U1", "num": "R5221-5", "norm_num": "R5221-5",
             "date_debut": "2024-01-01",
             "text": "L'autorisation de travail mentionnée à l'article L. 5221-9 du présent code est délivrée par le préfet.",
             "paragraphs": []},
            {"code_slug": "code_travail", "art_id": "U2", "num": "L5221-9", "norm_num": "L5221-9",
             "date_debut": "2020-01-01",
             "text": "Une autorisation spécifique est exigée.",
             "paragraphs": []},
        ]
        slugs = {a["code_slug"] for a in arts}
        (fp, rp, ctp), a2s = audit_jurisprudence.build_code_alias_matcher(slugs)
        prefixed = {"code_environnement", "code_commerce", "code_travail"}

        # 1A. Cycles
        cyc = legi_advanced_audit.detect_circular_references(
            arts, forward_pat=fp, reverse_pat=rp, code_tail_pat=ctp, alias_to_slug=a2s, prefixed_codes=prefixed
        )
        self.assertEqual(cyc["stats"]["strict_circular_definitions_2"], 1)

        # 1B. Dead code expiré
        dc = legi_advanced_audit.detect_expired_temporary_provisions(arts, max_expiry_year=2023)
        self.assertEqual(len(dc), 1)
        self.assertEqual(dc[0]["kind"], "EXPIRED_EXPERIMENTATION")
        self.assertEqual(dc[0]["expired_year"], 2022)

        # 2. Upcoming (VIGUEUR_DIFF + ABROGE_DIFF)
        tcache = {
            "vigueur_diff": [
                {"code_slug": "code_commerce", "art_id": "VD1", "num": "L225-28", "norm_num": "L225-28",
                 "date_debut": "2027-01-01", "source_act": "Ordonnance n° 2025-999",
                 "text": "Les élections prévues à l'article L. 423-2 du code du travail sont organisées de de façon libre.",
                 "paragraphs": []}
            ],
            "abroge_diff": [
                {"code_slug": "code_travail", "art_id": "U2", "num": "L5221-9", "norm_num": "L5221-9",
                 "date_debut": "2020-01-01", "date_fin": "2027-01-01",
                 "blame": {"label": "LOI n° 2026-100 du 1er mars 2026 - art. 4"}}
            ],
            "dead_all": {"code_travail": {"L423-2": ["ABROGE", "2008-05-01"]}},
            "dead_blame": {
                "code_travail::L423-2": {
                    "art_id": "LEGIARTI000006649999", "etat": "ABROGE", "date_fin": "2008-05-01",
                    "blame": {"nature": "ORDONNANCE", "numtexte": "2007-329", "datesignatexte": "2007-03-12",
                              "label": "Ordonnance n°2007-329 du 12 mars 2007 - art. 12"}
                }
            },
        }
        up = legi_advanced_audit.run_upcoming_audit(
            arts, tcache, forward_pat=fp, reverse_pat=rp, code_tail_pat=ctp, alias_to_slug=a2s, prefixed_codes=prefixed
        )
        self.assertEqual(up["stats"]["upcoming_link_breaks"], 1)
        self.assertEqual(up["stats"]["upcoming_orphan_decrees"], 1)
        self.assertEqual(up["stats"]["upcoming_vdiff_broken_refs"], 1)
        self.assertEqual(up["stats"]["upcoming_vdiff_quality_faults"], 1)

        # 3. Git blame archéologie
        fake_linter = {
            "dangling_ref_abroge": [
                {"src_code": "code_commerce", "src_art_id": "S1", "src_art_num": "L225-28",
                 "tgt_code": "code_travail", "tgt_art_num": "L. 423-2", "tgt_norm": "L423-2",
                 "tgt_etat": "ABROGE", "tgt_date_fin": "2008-05-01", "explicit": True, "snippet": "..."}
            ],
            "orphan_decrees": [],
        }
        bl = legi_advanced_audit.run_git_blame_archaeology(fake_linter, tcache)
        self.assertEqual(bl["stats"]["attributed_to_exact_act"], 1)
        self.assertEqual(bl["top_offending_acts"][0]["act_key"], "ORDONNANCE n° 2007-329 (2007)")
        self.assertGreater(bl["stats"]["mean_bug_age_years"], 18.0)

    def test_linter_dashboard_integrates_barometre_and_frozen_2222(self):
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            baro_p = tp / "baro.json"
            froz_p = tp / "froz.json"
            baro_p.write_text(json.dumps({
                "lois_total": 10, "mesures_total": 50, "pending_total": 3,
                "pending_gt_2y": 2, "pending_gt_5y": 1, "confirmed_active_gt2": 1,
                "confirmed_active_gt5": 1, "codified_confirmed_abroge": 1,
                "top_pending_laws_gt2y": [{"date_loi": "2019-03-23", "titre": "Loi Justice", "missing_count": 2, "total_expected": 10}],
                "confirmed_active_gt2_items": [{
                    "loi_id": "JORFTEXT000038261631", "date_loi": "2019-03-23", "age_years": 7.7,
                    "titre_loi": "Loi Justice 2019", "objet": "Seuil jugement sans audience",
                    "observations": "", "matched_code": "code_org_judiciaire",
                    "matched_art_num": "L212-5-2", "matched_art_id": "LEGIARTI000038264068",
                }],
                "confirmed_dead_items": [{
                    "loi_id": "JORFTEXT000000000001", "date_loi": "2015-01-01", "age_years": 11.0,
                    "titre_loi": "Loi ancienne", "objet": "Ancienne mesure",
                    "matched_code": "code_travail", "matched_art_num": "L999-1",
                    "confirmed_dead_etat": "ABROGE", "confirmed_dead_date": "2020-01-01",
                }],
            }), encoding="utf-8")
            froz_p.write_text(json.dumps({
                "piste1_frozen_2222": {
                    "total_frozen_2222": 1, "frozen_gt_2y": 1,
                    "items": [{
                        "code_slug": "code_transports", "art_id": "LEGIARTI000038500000",
                        "art_num": "L6323-2", "is_legislative": True, "origin_year": 2019,
                        "years_frozen": 7, "reason": "CONDITION_SUSPENSIVE_LOI",
                        "source_act": "LOI n°2019-486 du 22 mai 2019", "snippet": "ADP...",
                    }],
                }
            }), encoding="utf-8")
            res = build_linter_dashboard.build_linter_dashboard(
                linter_path=tp / "no_lint.json",
                drift_path=tp / "no_drift.json",
                logic_path=tp / "no_logic.json",
                advanced_path=tp / "no_adv.json",
                barometre_path=baro_p,
                missing_dec_path=froz_p,
                out_html=tp / "linter.html",
                out_summary=tp / "summary.json",
                out_csv=tp / "faults.csv",
                out_adv_summary=tp / "adv_sum.json",
            )
            self.assertEqual(res["by_family"]["missing_decree"], 3)
            html_txt = (tp / "linter.html").read_text(encoding="utf-8")
            self.assertIn("BAROMETRE_DECRET_MANQUANT", (tp / "faults.csv").read_text(encoding="utf-8"))
            self.assertIn("JORFTEXT000038261631", html_txt)

    def test_prompt_v3_reasoning_order_and_new_fields(self):
        # 1. Ordre « raisonnement d'abord » du schéma JSON V3.5
        keys = list(prompting.JSON_SCHEMA_V3["properties"].keys())
        self.assertLess(keys.index("articles_cles"), keys.index("categorie"))
        self.assertLess(keys.index("drapeaux"), keys.index("categorie"))
        self.assertLess(keys.index("scores"), keys.index("categorie"))
        self.assertLess(keys.index("justification"), keys.index("categorie"))
        self.assertEqual(keys[-1], "confiance")

        # 2. Validation d'un payload V3.5 complet (Code du travail + RENDRE_SUPPLETIF)
        raw_v3 = {
            "articles_cles": ["L. 2312-18"],
            "drapeaux": ["CONST", "OIT"],
            "scores": {
                "necessite_ordre_public": 2,
                "fardeau_bureaucratique": 5,
                "substituabilite": 4,
                "impact_economique": 5,
            },
            "justification": "La BDESE impose dès 50 salariés une base lourde facilement renvoyable à l'accord d'entreprise.",
            "categorie": "FACULTATIF",
            "action_recommandee": "RENDRE_SUPPLETIF",
            "vehicule_juridique": "LOI_ORDINAIRE",
            "public_impacte": "PME_TPE",
            "alternative": "accord d'entreprise libre ou comptes annuels",
            "proposition_concrete": "Relever le seuil BDESE à 250 salariés et la rendre supplétive (L. 2312-21).",
            "confiance": 88,
        }
        ok, norm, err = prompting.validate_classification(raw_v3)
        self.assertTrue(ok, err)
        self.assertEqual(norm["action_recommandee"], "RENDRE_SUPPLETIF")
        self.assertEqual(norm["scores"]["impact_economique"], 5)
        self.assertEqual(norm["public_impacte"], "PME_TPE")
        self.assertIn("OIT", norm["drapeaux"])
        self.assertIn("BDESE", norm["proposition_concrete"])

        # 3. Garde-fou anti-décret captif dès la validation
        captive = dict(raw_v3, vehicule_juridique="DECRET_AUTONOME", action_recommandee="ABROGER")
        ok2, norm2, _ = prompting.validate_classification(captive, has_base_legislative=True)
        self.assertTrue(ok2)
        self.assertEqual(norm2["vehicule_juridique"], "LOI_PUIS_DECRET")
        self.assertIn("DECRET_APPLICATION", norm2["drapeaux"])

        # 4. Injection des signaux V4 (alertes compilateur + flou) dans le user prompt
        up = prompting.build_user_prompt(
            code_titre="Code du travail",
            breadcrumb="Livre II > BDESE",
            section_id="LEGISCTA00001",
            nb_articles=3,
            nature_dominante="Législative (L.)",
            payload="Art. L. 2312-18...",
            truncated=False,
            linter_alerts=["DANGLING_ABROGE: Art. L. 2312-18 -> L. 123-4"],
            ambiguity_score_max=28,
        )
        self.assertIn("compilateur V4", up)
        self.assertIn("28/45", up)

    def test_local_cost_levers_overseas_filter_and_sibling_merge(self):
        # 1. Filtre Outre-mer (compteurs COM + adaptations DOM)
        self.assertTrue(extractor.is_overseas_section(
            "Chapitre IV : Dispositions applicables en Polynésie française",
            "Livre VII > Outre-mer > Polynésie française",
            counters_only=True,
        ))
        self.assertTrue(extractor.is_overseas_section(
            "Section 1 : Guadeloupe",
            "Livre V > Outre-mer > Guadeloupe",
            counters_only=False,
        ))
        self.assertFalse(extractor.is_overseas_section(
            "Section 1 : Guadeloupe",
            "Livre V > Outre-mer > Guadeloupe",
            counters_only=True,
        ))
        self.assertFalse(extractor.is_overseas_section(
            "Section 1 : Durée légale du travail",
            "Livre Ier > Titre II > Chapitre Ier > Section 1",
        ))

        # 2. Fusion micro-sections sœurs : fusionne même parent + même nature, ne mélange JAMAIS L. et R. !
        entries = [
            {"section_id": "S1", "code_slug": "code_travail", "code_id": "C1", "code_titre": "Code du travail",
             "title": "Sous-section 1", "path": "Livre I > Chapitre 1 > Sous-section 1", "depth": 3,
             "nb_articles": 1, "nature_dominante": "Législative (L. — Loi ordinaire)", "payload": "Art. L1 " + "a" * 300,
             "truncated": False, "articles": [], "base_l_list": [], "base_legislative_summary": "",
             "citations_externes_total": 2, "citations_externes_max": 2, "juri_decisions_total": 5,
             "juri_admin_count": 0, "juri_judiciaire_count": 5, "juri_constit_count": 0,
             "linter_alerts": ["A1"], "ambiguity_score_max": 10},
            {"section_id": "S2", "code_slug": "code_travail", "code_id": "C1", "code_titre": "Code du travail",
             "title": "Sous-section 2", "path": "Livre I > Chapitre 1 > Sous-section 2", "depth": 3,
             "nb_articles": 2, "nature_dominante": "Législative (L. — Loi ordinaire)", "payload": "Art. L2 " + "b" * 300,
             "truncated": False, "articles": [], "base_l_list": [], "base_legislative_summary": "",
             "citations_externes_total": 3, "citations_externes_max": 3, "juri_decisions_total": 4,
             "juri_admin_count": 0, "juri_judiciaire_count": 4, "juri_constit_count": 0,
             "linter_alerts": ["A2"], "ambiguity_score_max": 22},
            # Même parent mais nature R. -> NE DOIT PAS fusionner avec L. !
            {"section_id": "S3", "code_slug": "code_travail", "code_id": "C1", "code_titre": "Code du travail",
             "title": "Sous-section 3", "path": "Livre I > Chapitre 1 > Sous-section 3", "depth": 3,
             "nb_articles": 1, "nature_dominante": "Réglementaire (R. — Décret en Conseil d'État)", "payload": "Art. R1 " + "c" * 300,
             "truncated": False, "articles": [], "base_l_list": ["L. 1"], "base_legislative_summary": "Base L. 1",
             "citations_externes_total": 0, "citations_externes_max": 0, "juri_decisions_total": 0,
             "juri_admin_count": 0, "juri_judiciaire_count": 0, "juri_constit_count": 0,
             "linter_alerts": [], "ambiguity_score_max": 0},
        ]
        merged = extractor.merge_small_sibling_sections(entries, max_single_chars=2400, max_merged_chars=8000)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["nb_articles"], 3)
        self.assertEqual(merged[0]["juri_decisions_total"], 9)
        self.assertEqual(merged[0]["ambiguity_score_max"], 22)
        self.assertEqual(merged[1]["section_id"], "S3")

    def test_ig2_regdata_deontic_and_constitutive(self):
        from scripts import audit_ig2_regdata

        sample_articles = [
            {
                "code_slug": "code_commerce",
                "art_id": "LEGIARTI1",
                "num": "L100-1",
                "text": (
                    "L'employeur doit respecter les normes et est soumis à autorisation préalable. "
                    "Il est interdit de vendre sans agrément. Sauf convention contraire, la société peut déroger."
                ),
            },
            {
                "code_slug": "code_environnement",
                "art_id": "LEGIARTI2",
                "num": "L200-1",
                "text": (
                    "Il est institué, auprès du ministre chargé de l'environnement, une Commission nationale "
                    "de la transition écologique chargée d'émettre des avis. Le Gouvernement remet chaque année "
                    "au Parlement un rapport sur l'application du présent titre."
                ),
            },
        ]
        rep = audit_ig2_regdata.analyze_articles(sample_articles)
        dt = rep["summary"]["deontic_totals"]
        self.assertGreaterEqual(dt["must"], 1)
        self.assertGreaterEqual(dt["must_not"], 1)
        self.assertGreaterEqual(dt["prior_auth"], 1)
        self.assertGreaterEqual(dt["may"], 1)
        self.assertEqual(dt["suppletive"], 1)
        self.assertEqual(rep["summary"]["constitutive_instances_total"], 1)
        self.assertIn("Commission nationale de la transition", rep["constitutive_entities"][0]["entity_name"])
        self.assertEqual(rep["summary"]["parliament_reports_no_sanction_total"], 1)


if __name__ == "__main__":
    unittest.main()
