import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from agents.evrak_analiz.service import EvrakAnalysisService
from agents.llm_call import bind_structured, invoke_structured
from agents.mevzuat_rag.evren_runtime import httpx, pipeline_context


class StalledStructuredClient:
    def __init__(self):
        self.messages = None
        self.options = None
        self.cancelled = False

    def with_structured_output(self, schema, **options):
        return self

    async def ainvoke(self, messages, **options):
        self.messages = messages
        self.options = options
        try:
            await asyncio.sleep(60)
        finally:
            self.cancelled = True


class DocumentAgentBudgetTests(unittest.TestCase):
    def test_document_binding_overrides_shared_client_read_timeout_only_for_expert(self):
        requests = []

        def respond(request):
            requests.append(request)
            return httpx.Response(200, json={
                "id": "test", "object": "chat.completion", "created": 1, "model": "test",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"ok":true}'},
                             "finish_reason": "stop"}],
            })

        class Check(BaseModel):
            ok: bool

        with httpx.Client(transport=httpx.MockTransport(respond)) as http_client:
            client = ChatOpenAI(
                model="test", api_key="not-used", base_url="https://offline.invalid/v1",
                timeout=120.0, max_retries=0, http_client=http_client,
            )
            for document in (True, False):
                runnable = bind_structured(client, Check, document_request=document, include_raw=True)
                self.assertTrue(runnable.invoke("Offline check.")["parsed"].ok)
        options = requests[0].extensions["timeout"]
        self.assertIsNone(options["read"])
        for phase in ("connect", "pool", "write"):
            self.assertGreater(options[phase], 0)
        self.assertEqual(requests[1].extensions["timeout"]["read"], 120.0)

    def test_expert_budget_reaches_sdk_http_transport(self):
        requests = []

        async def respond(request):
            requests.append(request)
            return httpx.Response(200, json={
                "id": "chatcmpl-test", "object": "chat.completion", "created": 1, "model": "test",
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": json.dumps({
                        "document_type": {"label": "fixture", "confidence": 0.9},
                        "topic": "fixture", "purpose": "fixture", "intent": "fixture",
                        "summary": "fixture", "analysis_confidence": 0.9, "document_findings": [],
                    })},
                    "finish_reason": "stop",
                }],
            })

        http_client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        self.addCleanup(lambda: asyncio.run(http_client.aclose()))
        client = ChatOpenAI(
            model="test", api_key="not-used", base_url="https://offline.invalid/v1",
            timeout=120.0, max_retries=0, http_async_client=http_client,
        )
        result = EvrakAnalysisService(client).process_document(
            {}, {"text": "Synthetic document used to exercise the SDK."},
            expert_report=True, timeout_seconds=180.0,
        )

        self.assertEqual(result.evrak_analysis.analysis_status, "completed")
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].extensions["timeout"]["read"], 180.0)
        self.assertEqual(requests[0].extensions["timeout"]["connect"], 10.0)
        self.assertNotIn("timeout", json.loads(requests[0].content))

    def test_analysis_deadline_keeps_full_ocr_and_sends_only_selected_text(self):
        client = StalledStructuredClient()
        service = EvrakAnalysisService(client)
        raw = "Metin, " * 16100 + " modele gönderilmez."
        evidence = "Sayfa 6 — Bu belgenin amacı yıllık bakım sürecini düzenlemektir."
        with self.assertLogs("evren-runtime", level="INFO") as logs, pipeline_context() as request:
            result = service.process_document(
                {}, {"text": raw, "parsed_metadata": {"konu": "Yıllık bakım"}},
                evidence=evidence, question="Bu belgenin amacı nedir?", timeout_seconds=0.03,
            )

        self.assertTrue(client.cancelled)
        self.assertEqual(result.ocr.text, raw)
        self.assertEqual(result.evrak_analysis.topic, "Yıllık bakım")
        self.assertEqual(result.evrak_analysis.analysis_confidence, 0)
        self.assertEqual(result.evrak_analysis.purpose, "")
        self.assertIn("zaman sınırında", result.evrak_analysis.summary)
        self.assertIn(evidence, client.messages[1].content)
        self.assertIn("Bu belgenin amacı nedir?", client.messages[1].content)
        self.assertNotIn("modele gönderilmez", client.messages[1].content)
        self.assertEqual(client.options["max_tokens"], 1024)
        call = next(line for line in logs.output if "structured_llm_call" in line)
        self.assertIn(f"pipeline_id={request}", call)
        self.assertIn("operation=document_analysis", call)
        self.assertIn("error_type=TimeoutError", call)

    def test_semantic_deadline_returns_an_issue_and_uses_selected_text(self):
        validator_path = Path(__file__).resolve().parents[2] / "agents" / "dogrulama_agent"
        sys.path.insert(0, str(validator_path))
        try:
            from semantic_validator import SemanticValidator
        finally:
            sys.path.remove(str(validator_path))
        client = StalledStructuredClient()
        with self.assertLogs("evren-runtime", level="INFO") as logs:
            issues = SemanticValidator(client, structured_invoker=invoke_structured).validate(
                {"ocr": {"text": "Bu uzun OCR metni semantik sağlayıcıya gönderilmez."}},
                evidence="Sayfa 6 — İncelenen hüküm.", timeout_seconds=0.03,
            )
        self.assertTrue(client.cancelled)
        self.assertEqual([(item.field, item.severity.value) for item in issues], [
            ("validation.semantic", "medium"),
        ])
        self.assertIn("İncelenen hüküm", client.messages[1]["content"])
        self.assertNotIn("sağlayıcıya gönderilmez", client.messages[1]["content"])
        self.assertEqual(client.options["max_tokens"], 768)
        self.assertTrue(any(
            "operation=semantic_validation" in line and "error_type=TimeoutError" in line
            for line in logs.output
        ))

    def test_expert_document_result_preserves_grounded_finding_metadata(self):
        class ExpertClient:
            finish_reason = "stop"

            def with_structured_output(self, schema, include_raw=False, **binding):
                if not include_raw:
                    return self
                self.binding = binding

                async def ainvoke(messages, **options):
                    self.options = options
                    parsed = schema(
                        document_type={"label": "sözleşme", "confidence": 0.8},
                        topic="Bakım sözleşmesi", purpose="Bakım kayıtlarının teslimi",
                        intent="bilgi", summary="Kayıtların teslimi düzenleniyor.", analysis_confidence=0.8,
                        document_findings=[{
                            "section": "answer", "text": "Belge teslim şartını açıklar.",
                            "source_id": "P1", "evidence_quote": "Yüklenici kayıtları teslim eder.",
                        }],
                    )
                    return {
                        "raw": SimpleNamespace(response_metadata={"finish_reason": self.finish_reason}),
                        "parsed": parsed, "parsing_error": None,
                    }
                return SimpleNamespace(ainvoke=ainvoke)

        client = ExpertClient()
        service = EvrakAnalysisService(client)
        raw = "YAPIM SÖZLEŞMESİ\nMadde 1 – Yüklenici kayıtları teslim eder."
        kwargs = {
            "expert_report": True, "question": "Bu belge nedir?",
            "evidence": f"[P1 | Sayfa 1, Madde 1]\n{raw}", "timeout_seconds": 1,
        }
        accepted = service.process_document({}, {"text": raw}, **kwargs).model_dump()
        self.assertEqual(accepted["evrak_analysis"]["analysis_status"], "completed")
        self.assertEqual(accepted["evrak_analysis"]["document_findings"][0]["source_id"], "P1")
        self.assertEqual(client.binding["max_tokens"], 8192)
        self.assertEqual(client.options["max_tokens"], 8192)

        client.finish_reason = "length"
        incomplete = service.process_document({}, {"text": raw}, **kwargs).model_dump()
        self.assertEqual(incomplete["evrak_analysis"]["analysis_status"], "output_limit")
        self.assertEqual(incomplete["evrak_analysis"]["document_findings"], [])
        self.assertEqual(incomplete["ocr"]["text"], raw)
