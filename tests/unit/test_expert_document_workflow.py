"""Exercise the production document-question branches without model or network calls."""

from orkestrasyon.pipeline_telemetry import check_cancellation

import ast
import logging
from pathlib import Path
import re
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock
from uuid import uuid4

from agents.mevzuat_rag.evren_runtime import EvrenServiceError
from orkestrasyon.document_questions import (
    build_document_report,
    classify_document_question,
    verify_document_analysis, merge_document_report,
    has_grounded_document_analysis,
    has_reliable_document_evidence,
    select_document_evidence,
)
from orkestrasyon.document_reuse import DocumentQuestionError, DocumentReuse, DocumentSnapshot
from orkestrasyon.pipeline_telemetry import configure_pipeline, pipeline_step, skip_step, mark_pipeline_partial, remaining_pipeline_seconds
import os


_ORCHESTRATOR = Path(__file__).resolve().parents[2] / "orkestrasyon" / "orchestrator.py"
_PURPOSE = "Ekipman bakım sıklığını belirlemektir."
_OCR_PAGES = [
    "BAKIM TALİMATI\nKonu: Ekipman bakımı\nİlgili birim bakım kayıtlarını saklar.",
    "Amaç\nBu talimatın amacı ekipman bakım sıklığını belirlemektir.\nSayı: 120",
    "Dayanak: 5237 sayılı Kanun Madde 141 belgede anılmaktadır.",
]
_DOCUMENT = "\n\n".join(_OCR_PAGES)
_ANALYSIS = {
    "topic": "Ekipman bakımı",
    "purpose": _PURPOSE,
    "summary": "Bakım kayıtlarının saklanmasına ilişkin talimat.",
    "analysis_confidence": 0.91,
}
_LEGAL_SOURCE = {
    "metadata": {"law_number": "5237", "madde": "141", "law_name": "Örnek mevzuat kaydı"},
    "text": "Madde 141 – Kurmaca test kaydı.",
    "score": 0.6,
}
_LEGAL_REPORT = (
    "## KONU\nBakım belgesi\n\n"
    "## YÖNETİCİ ÖZETİ\nTest kaynağı belgenin hukuki etkisini belirlemeye yetmiyor.\n\n"
    "## HUKUKİ DAYANAKLAR\n5237 sayılı Kanun, Madde 141.\n\n"
    "## DETAYLI HUKUKİ DEĞERLENDİRME\nBelgedeki atıf, uygulanabilirliği tek başına göstermez.\n\n"
    "## RİSKLER VE EKSİKLİKLER\nUygulanabilirlik için bilgi eksik.\n\n"
    "## SONUÇ VE ÖNERİLEN İŞLEM\nTest raporu."
)
_OWNER = "a" * 32
_OTHER_OWNER = "b" * 32
_LEGAL_QUESTION = "Bu belgenin hukuki dayanağı nedir?"


class ExpertDocumentWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.clock = 0.0
        self.cache = DocumentReuse(ttl=10, now=lambda: self.clock)
        self.ocr = Mock(return_value={
            "document_info": {"document_id": "fixture", "page_count": len(_OCR_PAGES)},
            "input": {"clean_text": _DOCUMENT, "metadata": {"konu": "Ekipman bakımı"}},
        })
        self.classify = Mock(return_value={"final_label": "resmi_yazi", "confidence": 0.93})
        def analyze(**kwargs):
            evidence = select_document_evidence(
                _DOCUMENT, kwargs["question"], page_count=len(_OCR_PAGES), metadata={"konu":"Ekipman bakımı"},
            )
            source = next(excerpt for excerpt in evidence.excerpts if _PURPOSE.lower() in excerpt.text)
            intent = classify_document_question(kwargs["question"])
            answer = {
                "identity": "BAKIM TALİMATI ekipman bakımı hakkındadır.",
                "purpose": "Talimatın amacı ekipman bakım sıklığını belirlemektir.",
                "summary": "Talimat, bakım kayıtlarını saklar ve ekipmanın bakım sıklığını düzenler.",
            }.get(intent, "Belge, yıl içindeki ekipman bakımı düzenini ele alır.")
            findings = {
                "answer": answer, "basis": "Amaç bölümü bakım sıklığını tanımlar.",
                "analysis": "İnceleme ekipman bakım düzenine odaklanır.",
                "risk": "Bakım takviminin ayrıntıları bu pasajda açıklanmaz.",
                "conclusion": "Planlama yapılırken bakım sıklığı bölümü dikkate alınabilir.",
            }
            return {"evrak_analysis": {**_ANALYSIS, "analysis_status": "completed", "document_findings": [
                {"section": section, "source_id": source.source_id, "text": value, "evidence_quote": _PURPOSE.lower()}
                for section, value in findings.items()
            ]}}
        self.analyze = Mock(side_effect=analyze)
        self.retrieve = Mock(return_value=[_LEGAL_SOURCE])
        self.generate = Mock(return_value=_LEGAL_REPORT)
        self.route = Mock(return_value={"selected_department": "Test birimi"})
        self.validate = Mock(return_value={"status": "passed", "issues": [], "confidence": 0.9})
        self.claims = Mock(return_value=SimpleNamespace(accepted=[1, 2, 3, 4, 5], material_omissions=False))
        self.emit = Mock()
        self.namespace = {
            "Path": Path, "time": time, "uuid4": uuid4, "re": re, "os": os, "EVREN_MODEL": "fixture",
            "logger": logging.getLogger(__name__), "current_pipeline_id": lambda: "unit-workflow",
            "DocumentQuestionError": DocumentQuestionError, "DocumentSnapshot": DocumentSnapshot,
            "document_reuse": self.cache, "EvrenServiceError": EvrenServiceError,
            "emit_event": self.emit, "ocr_pipeline": SimpleNamespace(process_file=self.ocr),
            "classifier": SimpleNamespace(predict=self.classify),
            "evrak_service": SimpleNamespace(process_document=self.analyze),
            "retrieve_documents": self.retrieve, "generate_answer": self.generate,
            "normalize_question": lambda question: " ".join(question.split()),
            "route_unit": self.route, "expert_validation_service": SimpleNamespace(
                validate_document=self.validate, semantic_validator=SimpleNamespace(review_document_findings=self.claims, repair_document_findings=Mock(return_value=[])),
            ),
            "expert_report_sources": lambda answer, docs: docs,
            "build_document_report": build_document_report, "select_document_evidence": select_document_evidence,
            "classify_document_question": classify_document_question,
            "has_grounded_document_analysis": has_grounded_document_analysis,
            "verify_document_analysis": verify_document_analysis,
            "document_legal_sources": lambda documents: documents,
            "merge_document_report": merge_document_report,
            "has_reliable_document_evidence": has_reliable_document_evidence,
            "check_cancellation": check_cancellation, "configure_pipeline": configure_pipeline, "pipeline_step": pipeline_step,
            "skip_step": skip_step, "mark_pipeline_partial": mark_pipeline_partial,
            "remaining_pipeline_seconds": remaining_pipeline_seconds,
        }
        functions = {
            "process_expert_document_question", "process_input", "process_input_stream",
            "build_rag_sources", "extract_explicit_legal_references", "_expert_stage_budget", "_append_expert_summary_note",
        }
        tree = ast.parse(_ORCHESTRATOR.read_text(encoding="utf-8"))
        tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in functions]
        exec(compile(tree, str(_ORCHESTRATOR), "exec"), self.namespace)

    def request(self, question, *, token=None, owner=_OWNER):
        return self.namespace["process_input"](
            text=question,
            file=None if token else "temporary.pdf",
            mode="expert",
            document_scope=owner,
            document_token=token,
            document_name="bakim.pdf",
        )

    def test_five_questions_on_one_ocr_snapshot_and_repeat_legal_analysis(self):
        understanding = (
            ("Bu belge nedir?", "identity", "BAKIM TALİMATI"),
            ("Bu belgenin amacı nedir?", "purpose", _PURPOSE.rstrip(".").lower()),
            ("Bu belgeyi özetle.", "summary", "bakım kayıtlarını saklar"),
        )
        token = None
        answers = set()
        for question, intent, expected in understanding:
            with self.subTest(intent=intent):
                response = self.request(question, token=token)
                self.assertEqual(response["document_info"]["file_name"], "bakim.pdf")
                self.assertEqual(response["document_review"]["intent"], intent)
                self.assertEqual(response["document_review"]["legal_status"], "not_needed")
                self.assertEqual(response["document_review"]["ocr_reuse"], "hit" if token else "new")
                self.assertEqual(response["rag"]["sources"], [])
                self.assertEqual(response["validation"]["status"], "not_applicable")
                self.assertEqual(response["timing"]["rag"], 0)
                self.assertEqual(response["timing"]["validation"], 0)
                self.assertIn(expected, response["rag"]["answer"])
                self.assertEqual(response["rag"]["answer"].count("## "), 6)
                self.assertTrue(all(item["source_type"] == "document" for item in response["document_sources"]))
                answers.add(response["rag"]["answer"])
                token = response["document_reuse"]
        self.assertEqual(len(answers), 3)
        self.ocr.assert_called_once()
        for operation in (self.retrieve, self.generate, self.validate):
            operation.assert_not_called()
        self.analyze.assert_called()

        for question in (_LEGAL_QUESTION, "Bu belgeye itiraz edebilir miyim?"):
            with self.subTest(question=question):
                response = self.request(question, token=token)
                self.assertEqual(response["document_review"]["legal_status"], "citations_checked")
                self.assertEqual(response["document_review"]["analysis_status"], "completed")
                self.assertEqual(response["document_review"]["semantic_status"], "completed")
                self.assertEqual(response["rag"]["sources"][0]["law_number"], "5237")
                self.assertTrue(response["document_sources"])
                self.assertIn(question, self.generate.call_args.args[0])
                self.assertEqual(self.generate.call_args.kwargs["report_profile"], "document_legal")
                self.assertEqual(self.retrieve.call_args.kwargs, {"top_k": 7, "transform": False, "expert": True, "primary_question": question})
                self.assertIsNone(self.analyze.call_args.kwargs["timeout_seconds"])
        self.ocr.assert_called_once()
        self.classify.assert_called_once_with(_DOCUMENT)
        self.assertEqual(self.analyze.call_count, 5)
        self.assertEqual(self.generate.call_count, 2)
        self.assertEqual(self.validate.call_count, 2)
        repeated = self.request(_LEGAL_QUESTION, token=token)
        self.assertEqual(repeated["document_review"]["analysis_status"], "reused")
        self.assertEqual(self.analyze.call_count, 5)

    def test_unreadable_final_page_cannot_be_a_completed_report(self):
        self.ocr.return_value["document_info"]["page_count"] = 4
        pages = [*_OCR_PAGES, ""]
        self.ocr.return_value["input"].update(page_texts=pages, clean_text="\n\n".join(pages))
        result = self.request("Bu belgeyi açıkla.")
        self.assertFalse(result["success"])
        self.assertEqual(result["document_review"]["coverage"], "partial")
        self.assertEqual(result["document_review"]["outcome"], "partial")
        self.assertIn("(4)", result["rag"]["answer"])
        self.assertEqual(result["validation"]["status"], "needs_review")

    def test_semantically_rejected_document_claim_never_reaches_report(self):
        self.claims.return_value = SimpleNamespace(accepted=[1, 2, 4, 5], material_omissions=True)
        result = self.request("Bu belgeyi açıkla.")
        self.assertNotIn("İnceleme ekipman bakım düzenine odaklanır.", result["rag"]["answer"])
        self.assertEqual(result["document_review"]["outcome"], "partial")
        self.assertEqual(result["document_review"]["claim_review"], "incomplete")
        self.claims.return_value = None
        result = self.request("Bu belgeyi açıkla.", token=result["document_reuse"])
        self.assertEqual(result["document_review"]["claim_review"], "unavailable")
        self.assertEqual(result["evrak_analysis"]["document_findings"], [])
        self.assertEqual(self.analyze.call_count, 1)

    def test_citizen_upload_keeps_standard_router(self):
        router = self.namespace["detect_route"] = Mock(side_effect=RuntimeError("standard router"))
        for name in ("process_input", "process_input_stream"):
            with self.subTest(name=name), self.assertRaisesRegex(RuntimeError, "standard router"):
                result = self.namespace[name](text="Bu dosya ne hakkında?", file="temporary.pdf", mode="citizen")
                if name == "process_input_stream":
                    next(result)
        self.assertEqual(router.call_count, 2)
        self.ocr.assert_not_called()

    def test_analysis_timeout_preserves_ocr_and_does_not_cache_failure(self):
        self.analyze.side_effect = None
        self.analyze.return_value = {"evrak_analysis": {
            "topic": "Resmi Belge Analizi",
            "purpose": "Belge içeriğinin değerlendirilmesi",
            "analysis_confidence": 0.0,
            "analysis_status": "timeout",
        }}
        result = self.request(_LEGAL_QUESTION)
        self.assertEqual(result["document_review"]["analysis_status"], "timeout")
        self.assertEqual(result["document_review"]["legal_status"], "citations_checked")
        self.assertEqual(result["ocr"]["text"], _DOCUMENT)
        self.assertIn("Belge analizi tamamlanamadı", result["rag"]["answer"])
        self.assertIn("ekipman bakım sıklığını", self.generate.call_args.args[0])
        self.assertNotIn("Resmi Belge Analizi", self.retrieve.call_args.args[0])
        self.request(_LEGAL_QUESTION, token=result["document_reuse"])
        self.ocr.assert_called_once()
        self.assertEqual(self.analyze.call_count, 2)

    def test_source_mismatch_displays_the_real_issue_and_preserves_document_sources(self):
        self.generate.side_effect = EvrenServiceError(
            "source_mismatch", 502, "Hukuki dayanak kaynaklarla doğrulanamadı."
        )
        result = self.request(_LEGAL_QUESTION)
        self.assertEqual(result["document_review"]["legal_status"], "source_mismatch")
        self.assertEqual(result["rag"]["sources"], [])
        self.assertIn("Hukuki dayanak kaynaklarla doğrulanamadı.", result["rag"]["answer"])
        self.assertTrue(any("belgede anılmaktadır" in source["content"] for source in result["document_sources"]))
        self.assertEqual(result["ocr"]["text"], _DOCUMENT)
        self.assertTrue(result["document_sources"])
        self.validate.assert_not_called()

    def test_semantic_timeout_suppresses_unverified_legal_claims(self):
        self.generate.return_value = re.sub(
            r"## RİSKLER VE EKSİKLİKLER\n.*?\n\n", "", _LEGAL_REPORT, flags=re.S,
        )
        self.validate.return_value = {
            "status": "warning", "issues": [{"field": "validation.semantic", "type": "missing_data"}],
        }
        result = self.request(_LEGAL_QUESTION)
        self.assertEqual(result["document_review"]["semantic_status"], "unavailable")
        self.assertEqual(result["document_review"]["legal_status"], "semantic_unavailable")
        self.assertIn("Anlamsal doğrulama tamamlanamadı.", result["rag"]["answer"])
        self.assertNotIn("5237 sayılı Kanun, Madde 141", result["rag"]["answer"])
        self.assertEqual(result["rag"]["sources"], [])
        self.assertTrue(result["document_sources"])
        self.assertIsNone(self.validate.call_args.kwargs["semantic_timeout_seconds"])

    def test_token_scope_expiry_and_replacement_do_not_trigger_ocr(self):
        result = self.request("Bu belge nedir?")
        token = result["document_reuse"]
        self.assertRegex(token, r"^[A-Za-z0-9_-]{43}$")
        with self.assertRaises(DocumentQuestionError) as error:
            self.request("Bu belge nedir?", token=token, owner=_OTHER_OWNER)
        self.assertEqual(error.exception.status_code, 410)
        self.ocr.assert_called_once()

        replacement = self.request("Bu belge nedir?")["document_reuse"]
        self.assertNotEqual(token, replacement)
        with self.assertRaises(DocumentQuestionError):
            self.request("Bu belge nedir?", token=token)
        self.clock = 10
        with self.assertRaises(DocumentQuestionError) as expired:
            self.request("Bu belge nedir?", token=replacement)
        self.assertEqual(expired.exception.status_code, 410)
        self.assertEqual(self.ocr.call_count, 2)

    def test_sse_uses_same_report_and_reuse_scope(self):
        upload = self.request("Bu belge nedir?")
        token = upload["document_reuse"]
        stream = self.namespace["process_input_stream"]
        events = list(stream(text="Bu belgenin amacı nedir?", mode="expert",
                             document_scope=_OWNER, document_token=token))
        self.assertEqual([event["type"] for event in events], ["status", "token", "done"])
        self.assertIn(_PURPOSE.rstrip(".").lower(), events[1]["token"])
        self.assertEqual(events[-1]["result"]["document_review"]["ocr_reuse"], "hit")
        self.assertEqual(events[-1]["sources"], [])
        self.assertTrue(events[-1]["result"]["document_sources"])
        invalid = list(stream(text="Bu belge nedir?", mode="expert",
                              document_scope=_OTHER_OWNER, document_token=token))
        self.assertEqual(invalid[-1]["type"], "error")
        self.ocr.assert_called_once()
