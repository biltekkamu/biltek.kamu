"""Offline endpoint error checks without importing OCR/models/database services."""

import ast
from contextlib import nullcontext
import logging
from pathlib import Path
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock
import uuid
from orkestrasyon.document_reuse import DocumentQuestionError
from orkestrasyon.pipeline_telemetry import (
    PipelineCancelled, check_cancellation, configure_pipeline, current_pipeline_trace,
    finish_processing, mark_pipeline_failed, pipeline_step,
)


ROOT = Path(__file__).resolve().parents[2]
TIMEOUT_MESSAGE = "Mevzuat yanıtı zamanında alınamadı. Lütfen daha sonra yeniden deneyin."
ERROR_CASES = (
    (504, "timeout", TIMEOUT_MESSAGE, None),
    (429, "rate_limit", "Mevzuat hizmetinin istek sınırına ulaşıldı. Lütfen bir süre sonra yeniden deneyin.", 7),
    (503, "unavailable", "Mevzuat hizmetine şu anda ulaşılamıyor. Lütfen daha sonra yeniden deneyin.", None),
    (502, "rejected", "Mevzuat hizmeti isteği işleyemedi. Lütfen daha sonra yeniden deneyin.", None),
    (502, "incomplete", "Hukuki rapor tamamlanamadı. Lütfen daha sonra yeniden deneyin.", None),
    (502, "source_mismatch", "Yanıtın hukuki dayanakları kaynaklarla doğrulanamadı. Lütfen sorunuzu netleştirerek yeniden deneyin.", None),
)


class EvrenServiceError(Exception):
    def __init__(self, status_code, code, public_message, retry_after=None):
        super().__init__(public_message)
        self.status_code = status_code
        self.code = code
        self.public_message = public_message
        self.retry_after = retry_after


class HTTPException(Exception):
    def __init__(self, status_code, detail=None, headers=None):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.headers = headers


def load_endpoint(relative_path, function_name, overrides=None):
    tree = ast.parse((ROOT / relative_path).read_text(encoding="utf-8"))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == function_name)
    function.decorator_list = []
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        function,
    ], type_ignores=[])
    ast.fix_missing_locations(module)
    namespace = {
        "HTTPException": HTTPException, "EvrenServiceError": EvrenServiceError,
        "DocumentQuestionError": DocumentQuestionError,
        "configure_pipeline": configure_pipeline, "current_pipeline_trace": current_pipeline_trace,
        "mark_pipeline_failed": mark_pipeline_failed, "pipeline_step": pipeline_step,
        "PipelineCancelled": PipelineCancelled, "check_cancellation": check_cancellation,
        "finish_processing": finish_processing,
        "File": lambda **kwargs: None, "Form": lambda **kwargs: kwargs.get("default"),
        "JSONResponse": lambda **kwargs: SimpleNamespace(**kwargs),
        "StreamingResponse": lambda body, **kwargs: SimpleNamespace(body=body, **kwargs),
        "jsonable_encoder": lambda value: value,
        "record_dashboard_event": Mock(), "emit_event": Mock(),
        "check_rate_limit": lambda ip: True,
        "normalize_question": lambda question: question,
        "get_cached": lambda *args: None, "set_cache": Mock(),
        "retrieve_documents": lambda *args: [{"metadata": {"law_number": "1234"}}],
        "QueryResponse": lambda **kwargs: SimpleNamespace(**kwargs),
        "SourceResponse": lambda **kwargs: kwargs,
        "logger": Mock(), "logging": logging, "time": time, "uuid": uuid,
        "pipeline_context": nullcontext,
    }
    namespace.update(overrides or {})
    exec(compile(module, relative_path, "exec"), namespace)
    return namespace[function_name], namespace


def raise_error(error):
    def fail(*args, **kwargs):
        raise error
    return fail


def error_stream(error, *, first_token=None):
    def stream(*args, **kwargs):
        if first_token is not None:
            yield first_token
        raise error
    return stream


class EvrenApiErrorTests(unittest.TestCase):
    item = SimpleNamespace(question="Örnek soru", top_k=5, history=[])
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))

    def assert_public_error(self, error, expected):
        status, _, message, retry_after = expected
        self.assertEqual(error.status_code, status)
        self.assertEqual(error.detail, message)
        self.assertEqual(error.headers, {"Retry-After": str(retry_after)} if retry_after is not None else None)
        self.assertTrue(error.__suppress_context__)

    def test_process_maps_service_errors_and_never_records_success(self):
        for case in ERROR_CASES:
            with self.subTest(code=case[1]):
                process, ns = load_endpoint("backend/app.py", "process_document", {
                    "process_input": raise_error(EvrenServiceError(*case)),
                })
                with self.assertRaises(HTTPException) as caught:
                    process(file=None, question="Örnek soru", mode="expert")
                self.assert_public_error(caught.exception, case)
                ns["record_dashboard_event"].assert_not_called()
                events = ns["emit_event"].call_args_list
                self.assertEqual(len(events), 2)
                self.assertTrue(all(event.args[1] == "error" for event in events))

    def test_process_unknown_error_hides_exception_body(self):
        process, _ = load_endpoint("backend/app.py", "process_document", {
            "process_input": raise_error(RuntimeError("SECRET_API_KEY raw upstream body")),
        })
        with self.assertRaises(HTTPException) as caught:
            process(file=None, question="Örnek soru", mode="citizen")
        self.assertEqual(caught.exception.status_code, 500)
        self.assertNotIn("SECRET", caught.exception.detail)
        self.assertTrue(caught.exception.__suppress_context__)

    def test_expert_document_is_processed_in_the_same_request(self):
        result = {"route": "document_question", "rag": {"answer": "Belge yaniti"}}
        process = Mock(return_value=result)
        handler, ns = load_endpoint("backend/app.py", "process_document", {"process_input": process})
        response = handler(file=None, question="Bu belge nedir?", mode="expert",
                           document_scope="a" * 32, document_token="token")
        self.assertEqual((response.status_code, response.content), (200, result))
        process.assert_called_once_with(file=None, text="Bu belge nedir?", mode="expert",
                                        document_scope="a" * 32, document_token="token", document_name=None)
        ns["record_dashboard_event"].assert_called_once()

    def test_cancelled_request_skips_dashboard_history(self):
        handler, ns = load_endpoint("backend/app.py", "process_document", {
            "process_input": raise_error(PipelineCancelled()),
        })
        response = handler(file=None, question="Soru", mode="citizen")
        self.assertEqual((response.status_code, response.content), (499, {"status": "cancelled"}))
        ns["record_dashboard_event"].assert_not_called()
        ns["emit_event"].assert_not_called()

    def test_process_preserves_non_2xx_for_a_useful_partial_document_report(self):
        detail = "Belge analizi zaman sınırında tamamlanamadı."
        handler, _ = load_endpoint("backend/app.py", "process_document", {
            "process_input": Mock(return_value={
                "route": "document_question",
                "rag": {"answer": "## KONU\nDoğrulanmış belge bilgisi"},
                "document_review": {"outcome": "partial", "error_status": 504, "error_message": detail},
            }),
        })
        response = handler(file=None, question="Belgenin amacı nedir?", mode="expert")
        self.assertEqual(response.status_code, 504)
        self.assertEqual(response.content["detail"], detail)
        self.assertIn("Doğrulanmış belge bilgisi", response.content["rag"]["answer"])

    def test_query_maps_service_errors_without_cache_or_exception_logging(self):
        for case in ERROR_CASES:
            with self.subTest(code=case[1]):
                query, ns = load_endpoint("agents/mevzuat_rag/app.py", "query_rag", {
                    "generate_answer": raise_error(EvrenServiceError(*case)),
                })
                with self.assertRaises(HTTPException) as caught:
                    query(self.item, self.request)
                self.assert_public_error(caught.exception, case)
                ns["set_cache"].assert_not_called()
                ns["logger"].exception.assert_not_called()

    def test_query_unknown_error_hides_exception_body_and_traceback(self):
        query, ns = load_endpoint("agents/mevzuat_rag/app.py", "query_rag", {
            "generate_answer": raise_error(RuntimeError("SECRET upstream payload")),
        })
        with self.assertRaises(HTTPException) as caught:
            query(self.item, self.request)
        self.assertEqual(caught.exception.status_code, 500)
        detail = caught.exception.detail
        self.assertEqual(set(detail), {"message", "request_id", "error"})
        self.assertEqual(detail["message"], "Soru işlenirken hata oluştu.")
        self.assertIsInstance(uuid.UUID(detail["request_id"]), uuid.UUID)
        self.assertEqual(detail["error"], "İşlem tamamlanamadı. Lütfen daha sonra yeniden deneyin.")
        self.assertNotIn("SECRET", str(detail))
        ns["logger"].exception.assert_not_called()
        self.assertNotIn("SECRET", repr(ns["logger"].mock_calls))

    def test_stream_initial_failures_are_http_errors_before_response_exists(self):
        for case in ERROR_CASES:
            with self.subTest(code=case[1]):
                response_factory = Mock()
                query, _ = load_endpoint("agents/mevzuat_rag/app.py", "query_stream", {
                    "generate_answer_stream": error_stream(EvrenServiceError(*case)),
                    "StreamingResponse": response_factory,
                })
                with self.assertRaises(HTTPException) as caught:
                    query(self.item, self.request)
                self.assert_public_error(caught.exception, case)
                response_factory.assert_not_called()

    def test_stream_started_failure_aborts_without_error_tokens_or_new_protocol(self):
        for error in (EvrenServiceError(*ERROR_CASES[0]), RuntimeError("SECRET raw upstream body")):
            with self.subTest(error=type(error).__name__):
                query, ns = load_endpoint("agents/mevzuat_rag/app.py", "query_stream", {
                    "generate_answer_stream": error_stream(error, first_token="İlk parça"),
                })
                response = query(self.item, self.request)
                self.assertEqual(response.media_type, "text/plain; charset=utf-8")
                self.assertEqual(next(response.body), "İlk parça")
                with self.assertRaises(RuntimeError) as caught:
                    next(response.body)
                self.assertEqual(str(caught.exception), "Mevzuat yanıt akışı tamamlanamadı.")
                self.assertTrue(caught.exception.__suppress_context__)
                self.assertNotIn("SECRET", repr(ns["logger"].mock_calls))

    def test_stream_unknown_initial_and_cleanup_errors_do_not_leak_bodies(self):
        query, ns = load_endpoint("agents/mevzuat_rag/app.py", "query_stream", {
            "generate_answer_stream": error_stream(RuntimeError("SECRET initial body")),
        })
        with self.assertRaises(HTTPException) as caught:
            query(self.item, self.request)
        self.assertEqual(caught.exception.status_code, 500)
        self.assertNotIn("SECRET", caught.exception.detail)
        self.assertNotIn("SECRET", repr(ns["logger"].mock_calls))

        class ClosingIterator:
            def __init__(self):
                self.tokens = iter(["Yanıt"])

            def __iter__(self):
                return self

            def __next__(self):
                return next(self.tokens)

            def close(self):
                raise RuntimeError("SECRET cleanup body")

        query, ns = load_endpoint("agents/mevzuat_rag/app.py", "query_stream", {
            "generate_answer_stream": lambda *args: ClosingIterator(),
        })
        self.assertEqual(list(query(self.item, self.request).body), ["Yanıt"])
        self.assertNotIn("SECRET", repr(ns["logger"].mock_calls))

    def test_success_payloads_and_plain_stream_tokens_are_preserved(self):
        success = {"status": "completed", "rag": {"answer": "Yanıt", "sources": []}}
        process, ns = load_endpoint("backend/app.py", "process_document", {"process_input": lambda **kwargs: success})
        self.assertIs(process(file=None, question="Soru", mode="citizen").content, success)
        ns["record_dashboard_event"].assert_called_once()
        ns["emit_event"].assert_not_called()
        query, _ = load_endpoint("agents/mevzuat_rag/app.py", "query_rag", {"generate_answer": lambda *args: "Yanıt"})
        self.assertEqual(query(self.item, self.request).answer, "Yanıt")
        stream, _ = load_endpoint("agents/mevzuat_rag/app.py", "query_stream", {
            "generate_answer_stream": lambda *args: iter(["İlk", " son"]),
        })
        self.assertEqual(list(stream(self.item, self.request).body), ["İlk", " son"])


if __name__ == "__main__":
    unittest.main()
