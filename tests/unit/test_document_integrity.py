"""Expert-document regression tests. No provider or OCR model is needed."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agents.document_limits import DocumentContextLimit, check_document_context, generation_failure
from agents.evrak_analiz.context_builder import ContextBuilder
from orkestrasyon.document_questions import (
    build_document_report, classify_document_question, grounded_document_findings, has_grounded_document_analysis,
    merge_document_report, select_document_evidence, verify_document_analysis,
)


class DocumentIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.source = "Başvuruyu kurul inceler. Madde 7 uyarınca iade mümkündür."
        self.text = "KAYIT YÖNETMELİĞİ\nMadde 2 – " + self.source + "\nMadde 7 – Eksik kayıtlar iade edilir."
        self.evidence = select_document_evidence(self.text, "Açıkla", page_count=1, max_chars=None)

    def finding(self, text, section="analysis"):
        return dict(text=text, section=section, source_id="P2", evidence_quote=self.source)

    def test_article_cross_reference_page_and_unrelated_numbers_are_not_support(self):
        good = self.finding("Madde 2 uyarınca inceleme görevi kurula verilmiştir.")
        bad = [
            self.finding("Madde 7 kurulun inceleme görevini düzenler."),
            self.finding("Sayfa 7 başvurulara ilişkin kuralı düzenler."),
            self.finding("İnceleme 2 gün içinde yapılır."),
            self.finding("Kurulun başvuruyu inceleme süresi 1 gündür."),
            self.finding("Kurulun başvuruyu inceleme süresi 7 gündür."),
            {**good, "evidence_quote": "Başvuruyu herkes inceler."},
        ]
        facts = grounded_document_findings({"document_findings": [*bad, good]}, self.evidence)
        self.assertEqual([text for text, _ in facts["analysis"]], [good["text"]])

    def test_unique_quote_recovers_its_true_anchor_before_semantic_verification(self):
        validator = Mock()
        validator.review_document_findings.return_value = SimpleNamespace(accepted=[1], material_omissions=False)
        validator.repair_document_findings.return_value = []
        finding = {**self.finding("Kurul, dosyayı incelemekle görevlidir."), "source_id": "P3"}
        draft = {"document_findings": [finding], "analysis_status": "completed"}
        checked = verify_document_analysis(draft, self.evidence, "Açıkla", validator)
        self.assertEqual(checked["document_findings"][0]["source_id"], "P2")
        self.assertEqual(validator.review_document_findings.call_args.args[2][0]["source_id"], "P2")
        repeated = select_document_evidence(self.text + "\nMadde 8 – " + self.source, "Açıkla",
                                            page_count=1, max_chars=None)
        self.assertFalse(verify_document_analysis(draft, repeated, "Açıkla", validator)["document_findings"])

    def test_all_checked_claims_reach_single_report(self):
        items = [self.finding("Kurulun başvuru dosyasını incelemesi gerekir.", "answer")]
        items += [self.finding("İnceleme görevini kurul yerine getirir " + "a" * i + ".") for i in range(1, 31)]
        validator = Mock()
        validator.review_document_findings.return_value = SimpleNamespace(
            accepted=list(range(1, 32)), material_omissions=False,
        )
        checked = verify_document_analysis({"document_findings": items, "analysis_status": "completed"},
                                           self.evidence, "Açıkla", validator)
        report = merge_document_report("## KONU\nKayıt\n\n## YÖNETİCİ ÖZETİ\nKarar", checked, self.evidence)
        self.assertEqual(report.count("Sayfa 1, Madde 2"), 31)
        self.assertEqual(report.count("## DETAYLI HUKUKİ DEĞERLENDİRME"), 1)
        self.assertNotIn("## RİSKLER VE EKSİKLİKLER", report)

    def test_explicit_limits_fail_before_truncating_content(self):
        question = "Soru " * 250 + "SON SORU"
        text = "Metin " * 4000 + "SON HÜKÜM"
        context = ContextBuilder.build_analysis_context({"text": text}, question=question, expert_report=True)
        self.assertIn(text, context)
        self.assertIn(question, context)
        with patch.dict(os.environ, EVREN_DOCUMENT_CONTEXT_TOKENS="16000", EVREN_DOCUMENT_TOKENIZER_PATH=""):
            with self.assertRaises(DocumentContextLimit):
                check_document_context([{"content": context}], 8192)
            check_document_context([{"content": "Kısa metin."}], 8192)
        self.assertEqual(generation_failure(DocumentContextLimit()), "context_limit")
        for reason, expected in (("context_limit", "bağlam sınırına"), ("output_limit", "çıktı sınırına")):
            draft = {"analysis_status": reason, "document_findings": [self.finding("Gösterilmemesi gereken sonuç.")]}
            report = build_document_report("Açıkla", self.evidence, analysis=draft)
            self.assertIn(expected, report)
            self.assertNotIn("Gösterilmemesi", report)
            self.assertFalse(has_grounded_document_analysis(draft, self.evidence))

    def test_purpose_synthesis_needs_both_quotes_and_rechecks_repairs(self):
        question = "Bu belgenin amacı nedir?"
        evidence = select_document_evidence(self.text, question, page_count=1, max_chars=None)
        validator = Mock()
        validator.review_document_findings.side_effect = [
            SimpleNamespace(accepted=[1], material_omissions=False),
            SimpleNamespace(accepted=[2], material_omissions=False),
        ]
        answer = self.finding("Başvuru incelemesi ve eksik kayıtların iadesini düzenler.", "answer")
        answer["supporting_sources"] = [{"source_id": "P3", "evidence_quote": "Eksik kayıtlar iade edilir."}]
        validator.repair_document_findings.side_effect = [[], [answer]]
        draft = dict(analysis_status="completed", document_findings=[self.finding("Başvuruları kurul değerlendirir.")])
        checked = verify_document_analysis(draft, evidence, question, validator)
        self.assertTrue(has_grounded_document_analysis(checked, evidence))
        self.assertEqual(len(checked["document_findings"]), 2)
        report = build_document_report(question, evidence, analysis=checked)
        self.assertIn("Metinden çıkarım", report)
        self.assertIn("Sayfa 1, Madde 2 · Sayfa 1, Madde 7", report)
        answer["supporting_sources"][0]["evidence_quote"] = "İade için süre 20 gündür."
        self.assertFalse(grounded_document_findings({"document_findings": [answer]}, evidence))

    def test_general_analysis_requests_use_the_document(self):
        for question in ("Belgeyi analiz et", "Detaylı incele", "Bu evrakı değerlendir."):
            self.assertEqual(classify_document_question(question), "summary")
        self.assertEqual(classify_document_question("Hukuka uygunluğunu analiz et."), "legal")
