"""Explicit live A/B: frozen retrieval, real Evren, isolated /process ASGI route.

No OCR/office models are imported. The production endpoint and text workflow
are loaded from AST; telemetry/dashboard writes are disabled in the fixture.
Answers and source text remain in memory; results contain metrics only.
"""
import argparse
import ast
import asyncio
from dataclasses import replace
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, Generator, Optional
import uuid

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, UploadFile, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from openai import AsyncOpenAI

from .evren_runtime import EvrenRequestPolicy, EvrenServiceError, complete_with_retry, httpx, pipeline_context

ROOT = Path(__file__).resolve().parents[2]
QUESTION = 'hırsızlık suçu cezası nedir?'


def definitions(source, names):
    tree = ast.parse(source)
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    for node in nodes:
        node.decorator_list = []
    return nodes


def source_checks(text, documents):
    def article(value):
        normalized = str(value).casefold().replace('\u0307', '').strip()
        if not normalized.startswith(('madde', 'ek madde', 'geçici madde')):
            normalized = 'madde ' + normalized
        return ' '.join(normalized.split())
    allowed = {article((d.get('metadata') or {}).get('madde', '')) for d in documents}
    cited = {article(m.group(0).replace('m.', 'madde')) for m in re.finditer(r'(?:ek\s+madde|geçici\s+madde|madde|m\.)\s*\d+[a-z]?', text, re.I)}
    laws = {str((d.get('metadata') or {}).get('law_number', '')) for d in documents}
    cited_laws = set(re.findall(r'\b(\d{3,5})\s+sayılı\b', text, re.I))
    headings = re.findall(r'^## (.+)$', text, re.M)
    required = ['KONU', 'YÖNETİCİ ÖZETİ', 'HUKUKİ DAYANAKLAR', 'DETAYLI HUKUKİ DEĞERLENDİRME', 'RİSKLER VE EKSİKLİKLER', 'SONUÇ VE ÖNERİLEN İŞLEM']
    return dict(sections_complete=headings == required, section_count=len(headings),
        word_count=len(re.sub(r'(?m)^\s*#{1,6}\s+', '', text).split()),
        cited_articles=len(cited), metadata_only_unmatched_articles=sorted(cited - allowed),
        metadata_only_unmatched_law_numbers=sorted(cited_laws - laws),
        ai_notice_count=len(re.findall(r'yapay zek[âa]', text, re.I)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', required=True)
    parser.add_argument('--cases', nargs='+', choices=('before_2048', 'concise_2048', 'concise_1536'), default=['before_2048', 'concise_2048', 'concise_1536'])
    parser.add_argument('--before-service', type=Path, default=ROOT / 'storage/diagnostics/concise-ab/rag_service_before.py')
    parser.add_argument('--before-workflow', type=Path, default=ROOT / 'storage/diagnostics/concise-ab/orchestrator_before.py')
    args = parser.parse_args()
    if not args.before_service.is_file() or not args.before_workflow.is_file():
        parser.error('Before snapshots are required; provide --before-service and --before-workflow.')
    load_dotenv(ROOT / '.env')
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', EVREN_MAX_RETRIES='0')
    logging.basicConfig(level=logging.WARNING)
    output = ROOT / 'storage' / 'diagnostics' / ('concise-ab-' + uuid.uuid4().hex[:12])
    output.mkdir(parents=True)
    from . import rag_service as rag
    from orkestrasyon.router import detect_route
    from orkestrasyon.state import create_state
    start = time.monotonic()
    documents = rag.retrieve_documents(QUESTION, top_k=5)
    retrieval_seconds = time.monotonic() - start
    if not documents:
        raise RuntimeError('No sources: benchmark must not invent a legal answer.')
    fingerprint = hashlib.sha256(json.dumps(documents, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    before = args.before_service.read_text(encoding='utf-8')
    old_namespace = dict(rag.__dict__)
    tree = ast.parse(before)
    nodes = definitions(before, {'build_messages', 'compress_history', '_build_guarded_question', '_build_generation_context', 'build_context'})
    nodes += [n for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in {'EXPERT_SYSTEM_PROMPT', 'CITIZEN_SYSTEM_PROMPT'} for t in n.targets)]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'before.py', 'exec'), old_namespace)
    policy = replace(EvrenRequestPolicy.from_env(), max_retries=0)
    results = []
    for label in args.cases:
        budget = int(label.rsplit('_', 1)[1])
        metrics = {'case': label, 'live': True, 'sources': len(documents), 'source_fingerprint': fingerprint,
                   'max_tokens': budget, 'retrieval_seconds': round(retrieval_seconds, 3),
                   'allowed_source_ids': [{'law_number': (d.get('metadata') or {}).get('law_number'), 'article': (d.get('metadata') or {}).get('madde')} for d in documents]}
        async def complete(messages):
            statuses = []
            async def response_hook(response):
                statuses.append(response.status_code)
            async with httpx.AsyncClient(event_hooks={'response': [response_hook]}) as transport:
                async with AsyncOpenAI(api_key=os.getenv('EVREN_API_KEY', ''), base_url=os.getenv('EVREN_BASE_URL', 'https://evren-llmapi.ssyz.org.tr/v1'), max_retries=0, http_client=transport) as client:
                    response = await complete_with_retry(client, policy=policy, operation='rag_answer', source_count=len(documents),
                        model=rag.LLM_MODEL, messages=messages, temperature=0.0, max_tokens=budget, extra_body=rag.EVREN_EXTRA_BODY)
            metrics.update(upstream_http=statuses[-1] if statuses else None, finish_reason=response.choices[0].finish_reason,
                           input_tokens=getattr(response.usage, 'prompt_tokens', None), output_tokens=getattr(response.usage, 'completion_tokens', None))
            if response.choices[0].finish_reason != 'stop':
                raise EvrenServiceError('incomplete', 502, 'Hukuki rapor tamamlanamadı. Lütfen daha sonra yeniden deneyin.')
            return response.choices[0].message.content or ''

        def generate(question, docs, history=None, mode='expert', **kwargs):
            if label.startswith('before'):
                ns = old_namespace
                messages = ns['build_messages'](ns['_build_guarded_question'](question, docs, 'expert'), ns['_build_generation_context'](docs, 'expert'), mode='expert')
            else:
                messages = rag.build_messages(rag._build_guarded_question(QUESTION, docs, 'expert'), rag._build_generation_context(docs, 'expert'), mode='expert', report_profile='concise')
            metrics['prompt_chars'] = sum(len(m['content']) for m in messages)
            answer = asyncio.run(complete(messages))
            metrics.update(source_checks(answer, docs))
            if not label.startswith('before'):
                rag._validate_expert_citations(answer, docs)
                metrics['source_identity_check'] = 'passed_metadata_and_visible_excerpt'
            return answer

        # Freeze retrieval while keeping the production text workflow and route.
        source = args.before_workflow.read_text(encoding='utf-8')
        ns = dict(Path=Path, time=time, normalize_question=rag.normalize_question, retrieve_documents=lambda *a, **kw: documents,
                  generate_answer=generate, detect_route=detect_route, create_state=create_state, emit_event=lambda *a, **kw: None)
        exec(compile(ast.Module(body=definitions(source, {'run_real_rag', 'process_input'}), type_ignores=[]), 'workflow.py', 'exec'), ns)
        endpoint_ns = dict(ns, Any=Any, Optional=Optional, UploadFile=UploadFile, File=File, Form=Form,
                           HTTPException=HTTPException, JSONResponse=JSONResponse, jsonable_encoder=jsonable_encoder,
                           EvrenServiceError=EvrenServiceError, pipeline_context=pipeline_context,
                           record_dashboard_event=lambda **kw: None, logger=logging.getLogger('biltek-api'))
        endpoint_source = (ROOT / 'backend/app.py').read_text(encoding='utf-8')
        exec(compile(ast.Module(body=definitions(endpoint_source, {'process_document'}), type_ignores=[]), 'endpoint.py', 'exec'), endpoint_ns)
        app = FastAPI()
        app.post('/process')(endpoint_ns['process_document'])
        print(json.dumps({'starting': label, 'max_tokens': budget}), flush=True)
        started = time.monotonic()
        with TestClient(app) as client:
            response = client.post('/process', data={'question': QUESTION, 'mode': 'expert'})
        metrics.update(http_status=response.status_code, elapsed_seconds=round(time.monotonic() - started, 3))
        if response.status_code == 200:
            answer = response.json().get('rag', {}).get('answer') or ''
            metrics.update(source_checks(answer, documents))
        results.append(metrics)
        (output / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(metrics, ensure_ascii=False), flush=True)
    print('Results: ' + str(output), flush=True)


if __name__ == '__main__':
    main()
