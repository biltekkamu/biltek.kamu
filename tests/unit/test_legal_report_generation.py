"""Offline generation checks without importing model/database initialization."""

import ast
import logging
import os
from pathlib import Path
import re
import subprocess
import time
from types import SimpleNamespace
from typing import Any, Generator
import unittest
from unittest.mock import patch
from agents.document_limits import document_output_tokens, check_document_context
from agents.mevzuat_rag.evren_runtime import EvrenServiceError, expert_generation_timeout_seconds
from orkestrasyon.pipeline_telemetry import pipeline_step, remaining_pipeline_seconds


ROOT = Path(__file__).resolve().parents[2]
SERVICE_PATH = "agents/mevzuat_rag/rag_service.py"
# Pre-report compatibility baseline from upgraded-v2; never compare against HEAD.
BASELINE_REVISION = "b51528aa10beb7e8ac34376847348b122719554f"
HEADINGS = [
    "## KONU",
    "## YÖNETİCİ ÖZETİ",
    "## HUKUKİ DAYANAKLAR",
    "## DETAYLI HUKUKİ DEĞERLENDİRME",
    "## RİSKLER VE EKSİKLİKLER",
    "## SONUÇ VE ÖNERİLEN İŞLEM",
]
FUNCTIONS = {
    "build_context", "compress_history", "build_messages",
    "_build_guarded_question", "_get_expert_max_tokens", "_build_generation_context",
    "generate_answer", "generate_answer_stream",
    "document_legal_sources", "_document_articles_by_law", "expert_report_sources",
    "_report_budget", "_check_document_finish",
    "_expert_profile_rules", "select_expert_profile",
    "_validate_expert_citations",
    "_expert_source_ids", "_expert_source_pairs", "_expert_citation_ids", "_canonical_law",
    "retrieve_concise_expert_sources",
    "_validate_document_legal_report", "_expert_request_options",
    "_is_mislabeled_law_source", "_retrieve_explicit_law_sources", "_retrieve_embedded_article",
}
CONSTANTS = {"EXPERT_SYSTEM_PROMPT", "CITIZEN_SYSTEM_PROMPT", "_MISLABELED_477_SOURCE"}
VALID_REPORT = "\n\n".join(
    f"{heading}\n1234 sayılı Örnek Kanun Ek Madde 1, başvuruyu belirli koşullara bağlar."
    for heading in HEADINGS
)


class FakeCompletions:
    def __init__(self, *, finish_reason="stop", content=" Rapor metni "):
        self.calls = []
        self.finish_reason = finish_reason
        self.content = content
        self.expert_stream = False

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("stream"):
            if self.expert_stream and kwargs.get("_evren_metadata"):
                return iter([SimpleNamespace(choices=[SimpleNamespace(
                    delta=SimpleNamespace(content=self.content), finish_reason=self.finish_reason,
                )])])
            return iter([
                SimpleNamespace(choices=[SimpleNamespace(
                    delta=SimpleNamespace(content="## KONU\n"), finish_reason=None,
                )]),
                SimpleNamespace(choices=[SimpleNamespace(
                    delta=SimpleNamespace(content="Rapor metni"), finish_reason=None,
                )]),
                SimpleNamespace(choices=[SimpleNamespace(
                    delta=SimpleNamespace(content=None), finish_reason=self.finish_reason,
                )]),
            ])
        return SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=self.content), finish_reason=self.finish_reason,
        )])


def load_generation(source, fake):
    """Execute only pure prompt/generation definitions with a fake API client."""
    tree = ast.parse(source)
    selected = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in FUNCTIONS:
            selected.append(node)
        elif isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in CONSTANTS
            for target in node.targets
        ):
            selected.append(node)
    namespace = {
        "Any": Any, "Generator": Generator, "time": time, "os": os,
        "re": re,
        "EvrenServiceError": EvrenServiceError,
        "document_output_tokens": document_output_tokens,
        "check_document_context": check_document_context,
        "expert_generation_timeout_seconds": expert_generation_timeout_seconds,
        "remaining_pipeline_seconds": remaining_pipeline_seconds,
        "pipeline_step": pipeline_step,
        "logger": logging.getLogger("test-legal-report"),
        "LLM_MODEL": "offline-fake-model",
        "EVREN_EXTRA_BODY": {"chat_template_kwargs": {"enable_thinking": False}},
        "evren_client": SimpleNamespace(
            chat=SimpleNamespace(completions=fake),
            policy=SimpleNamespace(total_timeout_seconds=120),
        ),
    }
    exec(compile(ast.Module(body=selected, type_ignores=[]), SERVICE_PATH, "exec"), namespace)
    return namespace


class LegalReportGenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.current_source = (ROOT / SERVICE_PATH).read_text(encoding="utf-8")
        cls.baseline_source = subprocess.run(
            ["git", "show", f"{BASELINE_REVISION}:{SERVICE_PATH}"], cwd=ROOT,
            check=True, capture_output=True, encoding="utf-8",
        ).stdout
        cls.documents = [{
            "metadata": {
                "law_name": "Örnek Kanun", "law_number": "1234", "madde": "Ek Madde 1",
            },
            "text": "Ek Madde 1 — Başvuru belirli koşullara bağlıdır.",
            "score": 0.8,
        }]

    def load_current(self, **kwargs):
        fake = FakeCompletions(**kwargs)
        return load_generation(self.current_source, fake), fake

    def test_document_law_headings_replace_stale_metadata_and_retain_full_source(self):
        first = "Madde 7 – " + "Başvuru belgeleri. " * 120 + "Son hüküm de görülmelidir."
        second = "İstisna GEÇİCİ MADDE 8/A – Yenileme başvuruları kapsam dışındadır."
        docs = [{"text": first + "\n\n" + second, "metadata": {"law_number": "1234", "madde": "5"}}]
        claim = "1234 sayılı Kanun Geçici Madde 8/A yenileme başvurusunu kapsam dışında tutar."
        wrong = "1234 sayılı Kanun Madde 5 yalnızca ilk başvuruları kapsar."
        draft = f"## KONU\nKapsam\n\n## YÖNETİCİ ÖZETİ\n{claim}\n\n## HUKUKİ DAYANAKLAR\n{wrong}"
        ns, fake = self.load_current(content=draft)
        fake.expert_stream = True
        args = {"mode": "expert", "report_profile": "document_legal"}
        with patch.dict(os.environ, {"EVREN_DOCUMENT_MAX_TOKENS": "6144"}):
            answer = ns["generate_answer"]("Kapsam nedir?", docs, **args)
            self.assertEqual("".join(ns["generate_answer_stream"]("Kapsam nedir?", docs, **args)), answer)
        self.assertIn(claim, answer)
        self.assertNotIn(wrong, answer)
        self.assertNotIn("## HUKUKİ DAYANAKLAR", answer)
        self.assertEqual(docs[0]["metadata"]["madde"], "5")
        for request in fake.calls:
            self.assertEqual(request["max_tokens"], 6144)
            self.assertIn(first, request["messages"][0]["content"])
            self.assertIn(second, request["messages"][0]["content"])
            self.assertNotIn("Madde: 5", request["messages"][-1]["content"])
        mapped = ns["document_legal_sources"](docs)
        sources = ns["expert_report_sources"](answer, mapped)
        self.assertEqual([source["text"] for source in sources], [second])
        self.assertEqual(sources[0]["metadata"]["madde"], "Geçici Madde 8/A")
        self.assertNotIn(second, ns["_build_generation_context"](docs, "expert"))
        linked = "1234 sayılı Kanun Madde 7 ve Geçici Madde 8/A birlikte değerlendirilir."
        accepted = ns["_validate_document_legal_report"](f"## KONU\nKapsam\n\n## YÖNETİCİ ÖZETİ\n{linked}", mapped)
        self.assertIn(linked, accepted)
        self.assertEqual(ns["expert_report_sources"](accepted, mapped), mapped)

    def test_document_legal_does_not_publish_model_page_numbers_or_uncited_summary(self):
        verified = "1234 sayılı Kanun Ek Madde 1 başvuruyu belirli koşullara bağlar."
        draft = (
            "## KONU\nBelgenin 43. sayfası\n\n## YÖNETİCİ ÖZETİ\nBaşvuru kesinlikle kabul edilir."
            f"\n\n## DETAYLI HUKUKİ DEĞERLENDİRME\n{verified}\n\n{verified} (Sayfa 72)"
            f"\n\n{verified} [P18]"
        )
        ns, _ = self.load_current(content=draft)
        answer = ns["generate_answer"]("Başvuru?", self.documents, mode="expert", report_profile="document_legal")
        self.assertEqual(answer.count(verified), 1)
        self.assertNotIn("kesinlikle", answer)
        self.assertNotIn("sayfa", answer.lower())
        self.assertNotIn("P18", answer)
        self.assertIn("rapordan çıkarıldı", answer)

    def test_document_legal_rejects_context_overflow_and_incomplete_generation(self):
        ns, fake = self.load_current(content=VALID_REPORT)
        fake.expert_stream = True
        options = {"mode": "expert", "report_profile": "document_legal"}
        for name in ("generate_answer", "generate_answer_stream"):
            def run():
                return "".join(ns[name]("Başvuru?", self.documents, **options))
            with patch.dict(os.environ, {"EVREN_DOCUMENT_CONTEXT_TOKENS": "256"}):
                before = len(fake.calls)
                with self.assertRaises(EvrenServiceError) as caught:
                    run()
                self.assertEqual(caught.exception.code, "context_limit")
                self.assertEqual(len(fake.calls), before)
            for reason, code in (("length", "output_limit"), (None, "incomplete"), ("content_filter", "incomplete")):
                fake.finish_reason = reason
                with self.subTest(name=name, reason=reason), self.assertRaises(EvrenServiceError) as caught:
                    run()
                self.assertEqual(caught.exception.code, code)

    def test_document_legal_partial_keeps_independent_citations_and_does_not_retry(self):
        valid_claim = "1234 sayılı Örnek Kanun Ek Madde 1 başvuruyu belirli koşullara bağlar."
        invalid_claim = "3005 sayılı Kanun Madde 45 uyarınca itiraz edilebilir."
        draft = "\n\n".join(f"{heading}\n{valid_claim}\n\n{invalid_claim}" for heading in HEADINGS)
        ns, fake = self.load_current(content=draft)
        with patch.dict(os.environ, {"EVREN_DOCUMENT_RAG_TIMEOUT_SECONDS": "32"}):
            report = ns["generate_answer"](
                "Belgeye itiraz edebilir miyim?", self.documents, mode="expert", report_profile="document_legal",
            )
        self.assertIn(valid_claim, report)
        self.assertNotIn(invalid_claim, report)
        self.assertIn("Kaynaklarla doğrulanamayan hukuki değerlendirmeler rapordan çıkarıldı.", report)
        self.assertEqual(re.findall(r"^## .+$", report, re.MULTILINE), HEADINGS)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0]["_evren_metadata"], {
            "operation": "document_legal", "sources": 1,
        })

    def test_document_legal_failure_has_no_fixed_report_or_unverified_stream(self):
        draft = "\n\n".join(f"{heading}\n3005 sayılı Kanun Madde 45 uygulanır." for heading in HEADINGS)
        ns, fake = self.load_current(content=draft)
        upstream = fake.create

        def create(**kwargs):
            if kwargs.get("stream"):
                fake.calls.append(kwargs)
                return iter([SimpleNamespace(choices=[SimpleNamespace(
                    delta=SimpleNamespace(content=draft), finish_reason="stop",
                )])])
            return upstream(**kwargs)

        fake.create = create
        args = ("Hukuki dayanağı nedir?", self.documents)
        options = {"mode": "expert", "report_profile": "document_legal"}
        with self.assertRaises(EvrenServiceError) as sync_error:
            ns["generate_answer"](*args, **options)
        with self.assertRaises(EvrenServiceError) as stream_error:
            next(ns["generate_answer_stream"](*args, **options))
        self.assertEqual(sync_error.exception.code, "source_mismatch")
        self.assertEqual(stream_error.exception.code, "source_mismatch")
        self.assertEqual(len(fake.calls), 2)

    def test_document_legal_requires_a_paired_citation_in_basis_or_detail(self):
        ns, _ = self.load_current()
        docs = [
            {"metadata": {"law_number": "3005", "madde": "1"}, "text": "Madde 1 – Birinci hüküm."},
            {"metadata": {"law_number": "5237", "madde": "45"}, "text": "Madde 45 – İkinci hüküm."},
        ]
        for unsupported in (
            "Yedi gün içinde itiraz edebilirsiniz.",
            "3005 sayılı Kanun Madde 45 uyarınca yedi gün içinde itiraz edebilirsiniz.",
        ):
            with self.subTest(unsupported=unsupported), self.assertRaises(EvrenServiceError) as caught:
                draft = "\n\n".join(f"{heading}\n{unsupported}" for heading in HEADINGS)
                ns["_validate_document_legal_report"](draft, docs)
            self.assertEqual(caught.exception.code, "source_mismatch")

    def test_document_legal_drops_uncited_and_cross_law_blocks_from_basis(self):
        ns, _ = self.load_current()
        docs = [{
            "metadata": {"law_number": "1234", "madde": "1"},
            "text": "Madde 1 – Birinci hüküm. 3005 sayılı Kanuna da atıf yapılır.",
        }]
        verified = "1234 sayılı Kanun Madde 1 başvuru şartlarını düzenler."
        cross_law = "3005 sayılı Kanun Madde 1 başvuruya izin verir."
        uncited = "Başvuru yedi gün içinde yapılmalıdır."
        draft = "\n\n".join(f"{heading}\n{verified}\n\n{cross_law}\n\n{uncited}" for heading in HEADINGS)
        report = ns["_validate_document_legal_report"](draft, docs)
        self.assertIn(verified, report)
        self.assertNotIn(cross_law, report)
        self.assertNotIn(uncited, report)
        self.assertIn("Kaynaklarla doğrulanamayan hukuki değerlendirmeler rapordan çıkarıldı.", report)

    def test_document_legal_keeps_relevant_sections_and_discards_empty_optional_heading(self):
        ns, _ = self.load_current()
        legal_block = "1234 sayılı Örnek Kanun Ek Madde 1 başvuruyu belirli koşullara bağlar."
        document_fact = "Belgede başvuruya ilişkin tarih belirtilmiştir."
        draft = "\n\n".join(
            f"{heading}\n{legal_block if index in (2, 3) else document_fact}"
            for index, heading in enumerate(HEADINGS[:4])
        )
        self.assertEqual(ns["_validate_document_legal_report"](draft + "\n\n" + HEADINGS[4], self.documents), draft)

    def test_summary_can_carry_the_entire_report(self):
        ns, _ = self.load_current()
        validate = ns["_validate_document_legal_report"]
        for body in (
            "1234 sayılı Örnek Kanun Ek Madde 1, başvuruyu belirli koşullara bağlar.",
            "İtiraz süresi mevcut kaynaklarla doğrulanamadı.",
            "Mevcut kaynaklarla itiraz süresi belirlenemedi.",
        ):
            draft = f"## KONU\nBaşvuru\n\n## YÖNETİCİ ÖZETİ\n{body}"
            self.assertEqual(validate(draft, self.documents), draft)
        for body in ("3005 sayılı Kanun Madde 45 uygulanır.", "Yedi gün içinde itiraz edilebilir."):
            with self.assertRaises(EvrenServiceError):
                validate(f"## KONU\nBaşvuru\n\n## YÖNETİCİ ÖZETİ\n{body}", self.documents)

    def test_rejected_optional_section_is_removed_without_placeholder(self):
        ns, _ = self.load_current()
        draft = (
            "## KONU\nBaşvuru\n\n## YÖNETİCİ ÖZETİ\n1234 sayılı Kanun Ek Madde 1 uygulanır."
            "\n\n## RİSKLER VE EKSİKLİKLER\n3005 sayılı Kanun Madde 45 yaptırım öngörür."
        )
        checked = ns["_validate_document_legal_report"](draft, self.documents)
        self.assertEqual(re.findall(r"^## .+$", checked, re.MULTILINE), HEADINGS[:2])
        self.assertIn("1234 sayılı", checked)
        self.assertNotIn("3005", checked)

    def test_explicit_law_lookup_resolves_slash_article_and_excludes_mislabeled_source(self):
        ns, _ = self.load_current()
        metadata = {"law_number": "477", "madde": "Madde 61/A", "source": "477_1964.txt"}
        query = unittest.mock.Mock(return_value={
            "documents": [["Madde 61/A – Hüküm metni."]],
            "metadatas": [[metadata]],
        })
        ns["collection"] = SimpleNamespace(query=query)
        sources = ns["_retrieve_explicit_law_sources"](
            "477 sayılı Kanunun 61/A maddesi hakkında", [0.0], 5,
        )
        self.assertEqual(sources[0]["metadata"], metadata)
        filters = query.call_args.kwargs["where"]["$and"]
        self.assertIn({"law_number": "477"}, filters)
        self.assertIn({"source": {"$ne": ns["_MISLABELED_477_SOURCE"]}}, filters)
        self.assertIn("Madde 61/A", filters[-1]["madde"]["$in"])
        ns["_validate_expert_citations"]("477 sayılı Kanun, Madde 61/A", sources)

    def test_explicit_lookup_recovers_article_inside_a_differently_labeled_chunk(self):
        ns, _ = self.load_current()
        metadata = {"law_number": "5237", "madde": "140", "source": "TCK.txt"}
        query = unittest.mock.Mock(side_effect=[
            {"documents": [[]], "metadatas": [[]]},
            {"documents": [["Madde 140- Önceki hüküm.\n\nHırsızlık Madde 141- Hüküm."]],
             "metadatas": [[metadata]]},
        ])
        ns["collection"] = SimpleNamespace(query=query)
        sources = ns["_retrieve_explicit_law_sources"]("5237 sayılı Kanun Madde 141 nedir?", [0.0], 5)
        self.assertEqual(sources[0]["metadata"]["madde"], "141")
        self.assertEqual(sources[0]["text"], "Hırsızlık Madde 141- Hüküm.")
        self.assertEqual(metadata["madde"], "140")
        ns["_validate_expert_citations"]("5237 sayılı Kanun, Madde 141", sources)

    def test_expert_prompt_lists_available_sections_and_source_rules(self):
        ns, _ = self.load_current()
        prompt = ns["EXPERT_SYSTEM_PROMPT"]
        self.assertEqual(re.findall(r"^## .+$", prompt, flags=re.MULTILINE), HEADINGS)
        for rule in (
            "Her bağımsız hukuki iddiayı", "Madde, Ek Madde ve Geçici",
            "Her raporda aşağıdaki iki başlığı", "Boş başlık veya genel dolgu üretme",
            "yalnızca ilgili ve desteklenen içerik varsa",
        ):
            self.assertIn(rule, prompt)
        self.assertNotIn("400–700", prompt)

    def test_expert_normal_and_stream_receive_identical_source_guard(self):
        history = [{"role": "user", "content": "Önceki soru"}]
        for budget in (1536, 2048):
            with self.subTest(budget=budget):
                ns, fake = self.load_current(content=VALID_REPORT)
                fake.expert_stream = True
                with patch.dict(os.environ, {"EVREN_EXPERT_MAX_TOKENS": str(budget)}):
                    answer = ns["generate_answer"]("Başvuru şartları?", self.documents, history, mode="expert")
                    tokens = list(ns["generate_answer_stream"](
                        "Başvuru şartları?", self.documents, history, mode="expert",
                    ))
                self.assertEqual(answer, VALID_REPORT)
                self.assertEqual(tokens, [VALID_REPORT])
                normal, stream = fake.calls
                self.assertEqual(normal["messages"], stream["messages"])
                system = normal["messages"][0]["content"]
                self.assertIn("[KAYNAK 1] Ek Madde 1 |", system)
                self.assertNotIn("Madde Ek Madde 1", system)
                guarded = normal["messages"][-1]["content"]
                self.assertIn("Kanun No: 1234 | Madde: Ek Madde 1", guarded)
                self.assertIn("KANUN–MADDE EŞLEŞMELERİ", guarded)
                self.assertIn("Başvuru şartları?", guarded)
                self.assertIn("1234 sayılı düzenleme: ek madde 1", guarded)
                self.assertEqual(normal["max_tokens"], budget)
                self.assertEqual(stream["max_tokens"], budget)
                self.assertEqual(normal["temperature"], 0.0)
                self.assertEqual(stream["temperature"], 0.1)
                self.assertTrue(stream["stream"])

    def test_expert_context_fixes_only_generated_article_labels(self):
        ns, _ = self.load_current()
        articles = ("1", "Madde 1", "Ek Madde 1", "Geçici Madde 1", "GEÇİCİ MADDE 2")
        body = "Kaynak metni: Madde Ek Madde 1 ve [KAYNAK 1] aynen kalmalıdır."
        documents = [
            {"metadata": {"law_name": "Örnek", "madde": article}, "text": body}
            for article in articles
        ]
        sections = ns["_build_generation_context"](documents, "expert").split("\n\n---\n\n")
        self.assertEqual(len(sections), len(articles))
        for index, (article, section) in enumerate(zip(articles, sections), start=1):
            header, _, actual_body = section.partition("\n")
            expected_article = f"Madde {article}" if article == "1" else article
            self.assertTrue(header.startswith(f"[KAYNAK {index}] {expected_article} |"), header)
            self.assertEqual(actual_body, body)
        self.assertEqual(ns["_build_generation_context"]([], "expert"), "")
        baseline = load_generation(self.baseline_source, FakeCompletions())
        for mode in ("citizen", "normal"):
            self.assertEqual(
                ns["_build_generation_context"](documents, mode),
                baseline["build_context"](documents),
            )

    def test_citizen_prompt_and_all_api_call_arguments_match_baseline(self):
        for mode in ("citizen", "normal"):
            for streaming in (False, True):
                for history in (None, [{"role": "user", "content": "Geçmiş soru"}]):
                    with self.subTest(mode=mode, streaming=streaming, history=history):
                        current, current_fake = self.load_current()
                        baseline_fake = FakeCompletions()
                        baseline = load_generation(self.baseline_source, baseline_fake)
                        self.assertEqual(current["CITIZEN_SYSTEM_PROMPT"], baseline["CITIZEN_SYSTEM_PROMPT"])
                        function = "generate_answer_stream" if streaming else "generate_answer"
                        with patch.dict(os.environ, {"EVREN_EXPERT_MAX_TOKENS": "invalid"}):
                            actual = current[function]("Şartlar nedir?", self.documents, history, mode=mode)
                            expected = baseline[function]("Şartlar nedir?", self.documents, history, mode=mode)
                            if streaming:
                                actual, expected = list(actual), list(expected)
                        self.assertEqual(actual, expected)
                        self.assertEqual(current_fake.calls, baseline_fake.calls)

    def test_unrelated_functions_and_constants_match_baseline_ast(self):
        current_tree = ast.parse(self.current_source)
        baseline_tree = ast.parse(self.baseline_source)
        current_functions = {
            node.name: node for node in current_tree.body if isinstance(node, ast.FunctionDef)
        }
        class NormalizeDiagnosticArguments(ast.NodeTransformer):
            """Ignore log payloads, preserving log call kind, position and control flow."""
            def visit_ExceptHandler(self, node):
                # Cancellation propagates through the existing fallback.
                if (isinstance(node.type, ast.Name) and node.type.id == "PipelineCancelled"
                        and len(node.body) == 1 and isinstance(node.body[0], ast.Raise)
                        and node.body[0].exc is None):
                    return None
                return self.generic_visit(node)

            def visit_Call(self, node):
                # Transport-only labels are removed by EvrenClient before
                # sending provider kwargs; they cannot alter retrieval logic.
                node.keywords = [kw for kw in node.keywords if kw.arg != '_evren_metadata']
                if (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "logger"
                    and node.func.attr in {"debug", "info", "warning", "error", "exception"}
                ):
                    node.args = []
                return self.generic_visit(node)

        def comparable_function(node):
            if node.name in {"transform_query", "compress_history"}:
                # Compare retrieval logic independently of transport and diagnostics.
                node = NormalizeDiagnosticArguments().visit(node)
            return ast.dump(node)

        for node in baseline_tree.body:
            if isinstance(node, ast.FunctionDef) and node.name not in {
                "generate_answer", "generate_answer_stream", "build_messages",
                "retrieve_documents",
            }:
                with self.subTest(function=node.name):
                    self.assertEqual(comparable_function(node), comparable_function(current_functions[node.name]))
        def constants(tree):
            return {
                target.id: ast.dump(node.value)
                for node in tree.body if isinstance(node, ast.Assign)
                for target in node.targets if isinstance(target, ast.Name)
                and target.id not in {"EXPERT_SYSTEM_PROMPT", "evren_client", "_MISLABELED_477_SOURCE"}
            }
        self.assertEqual(constants(current_tree), constants(baseline_tree))

    def test_expert_budget_is_bounded_and_invalid_config_falls_back(self):
        ns, _ = self.load_current()
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(ns["_get_expert_max_tokens"](), 4096)
        for value, expected in (("1536", 1536), ("2048", 2048), ("0", 1024), ("999999", 8192)):
            with self.subTest(value=value), patch.dict(os.environ, {"EVREN_EXPERT_MAX_TOKENS": value}):
                self.assertEqual(ns["_get_expert_max_tokens"](), expected)
        with patch.dict(os.environ, {"EVREN_EXPERT_MAX_TOKENS": "invalid"}):
            with self.assertLogs("test-legal-report", level="WARNING"):
                self.assertEqual(ns["_get_expert_max_tokens"](), 4096)

    def test_concise_retrieval_extracts_article_from_inside_another_article_chunk(self):
        ns, fake = self.load_current()
        metadata = {"law_number": "5237", "madde": "140", "document_name": "Türk Ceza Kanunu"}
        ns["collection"] = SimpleNamespace(get=lambda **kw: {
            "ids": ["combined"], "metadatas": [metadata],
            "documents": ["Madde 140- Önceki hüküm.\n\nHırsızlık Madde 141- (1) Bir yıldan üç yıla kadar hapis.\n(2) Mülga."],
        })
        documents = [{"metadata": {"law_number": "5237", "madde": "145"}, "text": "Hırsızlık"}]
        question = "hırsızlık suçü cezası nedir ?"
        result = ns["retrieve_concise_expert_sources"](question, [], 5)
        self.assertEqual(result[0]["metadata"]["madde"], "141")
        self.assertEqual(result[0]["direct_article_excerpt"], "Bir yıldan üç yıla kadar hapis.")
        self.assertEqual(metadata["madde"], "140")
        ns["_validate_expert_citations"]("5237 sayılı kanun, Madde 141.", result)
        fake.content = "\n\n".join(f"{heading}\n5237 sayılı Kanun, Madde 141. Bir yıldan üç yıla kadar hapis." for heading in HEADINGS)
        fake.expert_stream = True
        report = ns["generate_answer"](question, result, mode="expert")
        self.assertEqual(re.findall(r"^## .+$", report, re.MULTILINE), HEADINGS)
        self.assertIn("Bir yıldan üç yıla kadar hapis.", report)
        self.assertEqual("".join(ns["generate_answer_stream"](question, result, mode="expert")), report)
        self.assertEqual(len(result), 1)
        self.assertEqual(len(fake.calls), 2)
        self.assertIs(
            ns["retrieve_concise_expert_sources"]("Nitelikli hırsızlık cezası nedir?", documents, 5),
            documents,
        )

    def test_expert_report_with_no_verified_legal_blocks_raises_without_retry(self):
        draft = "\n\n".join(f"{heading}\n3005 sayılı Kanun, Madde 45 uygulanır." for heading in HEADINGS)
        ns, fake = self.load_current(content=draft)
        fake.expert_stream = True
        with self.assertRaises(EvrenServiceError) as error:
            ns["generate_answer"]("Soru", self.documents, mode="expert")
        self.assertEqual(error.exception.code, "source_mismatch")
        with self.assertRaises(EvrenServiceError):
            next(ns["generate_answer_stream"]("Soru", self.documents, mode="expert"))
        self.assertEqual(len(fake.calls), 2)

    def test_expert_length_finish_is_error_and_citizen_protocol_is_preserved(self):
        for budget in (1536, 2048):
            with self.subTest(budget=budget):
                ns, fake = self.load_current(finish_reason="length")
                with patch.dict(os.environ, {"EVREN_EXPERT_MAX_TOKENS": str(budget)}):
                    with self.assertLogs("test-legal-report", level="WARNING") as captured:
                        with self.assertRaises(EvrenServiceError) as normal_error:
                            ns["generate_answer"]("Soru", self.documents, mode="expert")
                        with self.assertRaises(EvrenServiceError) as stream_error:
                            list(ns["generate_answer_stream"]("Soru", self.documents, mode="expert"))
                self.assertEqual(normal_error.exception.code, 'incomplete')
                self.assertEqual(stream_error.exception.status_code, 502)
                self.assertEqual(len(captured.output), 2)
                self.assertIn("normal yanıt", captured.output[0])
                self.assertIn("stream", captured.output[1])
                self.assertEqual([call["max_tokens"] for call in fake.calls], [budget, budget])
        with self.assertNoLogs("test-legal-report", level="WARNING"):
            ns["generate_answer"]("Soru", self.documents, mode="citizen")
            list(ns["generate_answer_stream"]("Soru", self.documents, mode="citizen"))


if __name__ == "__main__":
    unittest.main()
