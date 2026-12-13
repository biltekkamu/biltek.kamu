"""Profile and workflow checks without importing OCR or retrieval models."""
import ast
from pathlib import Path
import time
import unittest
from types import SimpleNamespace

from test_legal_report_generation import load_generation, FakeCompletions, HEADINGS, VALID_REPORT
from agents.mevzuat_rag.evren_runtime import EvrenServiceError
from orkestrasyon.pipeline_telemetry import configure_pipeline, mark_pipeline_partial, pipeline_step, remaining_pipeline_seconds, skip_step

ROOT = Path(__file__).resolve().parents[2]


class ExpertProfileTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeCompletions()
        self.rag = load_generation((ROOT / 'agents/mevzuat_rag/rag_service.py').read_text(encoding='utf-8'), self.fake)
        self.documents = [{'metadata': {'law_name': 'Örnek Kanun', 'law_number': '1234', 'madde': 'Ek Madde 1'},
                           'text': 'Ek Madde 1 — Örnek kaynak metni.', 'score': 0.8}]

    def test_simple_questions_are_concise_but_documents_and_explicit_detail_are_not(self):
        select = self.rag['select_expert_profile']
        self.assertEqual(select('hırsızlık suçu cezası nedir?'), 'concise')
        for question in ('Ayrıntılı olarak açıkla', 'Birinci soru? İkinci soru?', 'x' * 401):
            self.assertEqual(select(question), 'detailed')
        self.assertEqual(select('Kısa belge konusu', has_document=True), 'detailed')

    def test_concise_normal_and_stream_have_same_source_rules_and_six_sections(self):
        self.fake.content = VALID_REPORT
        self.fake.expert_stream = True
        self.rag['generate_answer']('Soru', self.documents, mode='expert', report_profile='concise')
        list(self.rag['generate_answer_stream']('Soru', self.documents, mode='expert', report_profile='concise'))
        normal, stream = self.fake.calls
        self.assertEqual(normal['messages'], stream['messages'])
        system = normal['messages'][0]['content']
        self.assertNotIn('200-350', system)
        self.assertNotIn('400–700', system)
        self.assertIn('Ek Madde 1', system)
        self.assertIn('Kaynakta bulunmayan hüküm', system)
        self.assertEqual([line for line in system.splitlines() if line.startswith('## ')], HEADINGS)
        self.assertNotIn('200-350', self.rag['_expert_profile_rules']('detailed'))

    def workflow(self):
        calls = []
        def generate(question, documents, history=None, mode='citizen', report_profile='detailed'):
            calls.append((question, mode, report_profile))
            return 'Yanıt'
        def stream(*args, **kwargs):
            yield generate(*args, **kwargs)
        namespace = dict(normalize_question=lambda text: text, retrieve_documents=lambda *a, **kw: self.documents,
                         retrieve_concise_expert_sources=lambda question, documents, top_k: documents,
                         generate_answer=generate, generate_answer_stream=stream,
                         select_expert_profile=self.rag['select_expert_profile'], time=time,
                         configure_pipeline=configure_pipeline, pipeline_step=pipeline_step,
                         mark_pipeline_partial=mark_pipeline_partial, remaining_pipeline_seconds=remaining_pipeline_seconds,
                         skip_step=skip_step,
                         _expert_stage_budget=lambda *_: 1, EvrenServiceError=EvrenServiceError,
                         expert_validation_service=SimpleNamespace(semantic_validator=SimpleNamespace(validate=lambda *a, **kw: [])),
                         expert_report_sources=lambda answer, docs: docs,
                         emit_event=lambda *a, **kw: None)
        tree = ast.parse((ROOT / 'orkestrasyon/orchestrator.py').read_text(encoding='utf-8'))
        names = {'run_real_rag', '_run_expert_question', 'run_real_rag_stream', 'run_document_rag_stream', 'build_rag_sources'}
        exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names], type_ignores=[]), 'workflow.py', 'exec'), namespace)
        return namespace, calls

    def test_sync_workflow_does_not_wrap_expert_question_in_repeated_instructions(self):
        namespace, calls = self.workflow()
        namespace['run_real_rag']('Soru', mode='expert', report_profile='concise')
        self.assertEqual(calls[-1], ('Soru', 'expert', 'concise'))
        namespace['run_real_rag']('Belge analizi', mode='expert')
        self.assertEqual(calls[-1][2], 'detailed')

    def test_question_stream_is_concise_and_document_stream_remains_detailed(self):
        namespace, calls = self.workflow()
        events = list(namespace['run_real_rag_stream']('Soru?', mode='expert'))
        self.assertEqual(calls[-1], ('Soru?', 'expert', 'concise'))
        self.assertEqual(events[-1]['type'], 'done')
        list(namespace['run_document_rag_stream']('Belge analizi', mode='expert'))
        self.assertEqual(calls[-1], ('Belge analizi', 'expert', 'detailed'))

    def test_both_expert_question_paths_use_verified_heading_and_search_related_sources(self):
        namespace, calls = self.workflow()
        lookup = unittest.mock.Mock(return_value=self.documents)
        hybrid = unittest.mock.Mock(return_value=[])
        namespace.update(retrieve_concise_expert_sources=lookup, retrieve_documents=hybrid)
        question = 'hırsızlık suçü cezası nedir ?'

        namespace['run_real_rag'](question, mode='expert', report_profile='concise')
        list(namespace['run_real_rag_stream'](question, mode='expert'))

        self.assertEqual(lookup.call_args_list, [unittest.mock.call(question, [], 5)] * 2)
        self.assertEqual(calls, [(question, 'expert', 'concise')] * 2)
        self.assertEqual(hybrid.call_args_list, [unittest.mock.call(question, top_k=5, transform=False, expert=True)] * 2)

    def test_citizen_workflow_still_uses_its_existing_style(self):
        namespace, calls = self.workflow()
        namespace['run_real_rag']('Soru', mode='citizen')
        self.assertIn('3-5 kısa cümlede', calls[-1][0])
        self.assertEqual(calls[-1][1:], ('citizen', 'detailed'))

    def test_missing_sources_is_explained_in_summary_with_no_optional_sections(self):
        namespace, calls = self.workflow()
        namespace["retrieve_documents"] = lambda *args, **kwargs: []
        result = namespace["_run_expert_question"]("İtiraz süresi nedir?", 5, "detailed")
        self.assertEqual(result["report_review"]["error_status"], 502)
        self.assertIn("gerekli mevzuat kaynağı bulunamadı", result["rag"]["answer"])
        self.assertEqual(sum(line.startswith("## ") for line in result["rag"]["answer"].splitlines()), 2)
        self.assertEqual(calls, [])

    def test_source_identity_check_preserves_article_types_and_rejects_unlisted_citations(self):
        validate = self.rag['_validate_expert_citations']
        validate('1234 sayılı Örnek Kanun Ek Madde 1 uygulanır.', self.documents)
        for answer in ('5237 sayılı Kanun uygulanır.', 'Madde 1 uygulanır.', 'TCK m. 141 uygulanır.'):
            with self.subTest(answer=answer), self.assertRaises(EvrenServiceError) as caught:
                validate(answer, self.documents)
            self.assertEqual(caught.exception.code, 'source_mismatch')
            self.assertEqual(caught.exception.status_code, 502)

    def test_invalid_expert_answer_is_not_returned_but_citizen_output_is_unchanged(self):
        self.fake.content = '5237 sayılı Kanun Madde 141 uygulanır.'
        with self.assertRaises(EvrenServiceError):
            self.rag['generate_answer']('Soru', self.documents, mode='expert', report_profile='concise')
        self.assertEqual(self.rag['generate_answer']('Soru', self.documents, mode='citizen'), self.fake.content)

    def test_overlapping_source_articles_are_allowed_but_unseen_tail_is_not(self):
        docs = [{'metadata': {'law_number': '5237', 'madde': '145'},
                 'text': 'Madde 145 — Hüküm.\nMadde 146 — Başka hüküm.\nMadde 147 — Diğer hüküm.' + ' ' * 1800 + '\nMadde 148 — Sonraki hüküm.'}]
        validate = self.rag['_validate_expert_citations']
        validate('5237 sayılı Kanun m. 145, Madde 146 ve Madde 147.', docs)
        with self.assertRaises(EvrenServiceError):
            validate('Madde 148 uygulanır.', docs)
        validate('Bu bir açıklamam. 1. İlk işlem.', docs)


if __name__ == '__main__':
    unittest.main()
