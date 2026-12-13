"""Bounded live comparison for the reported public question; never prints answers.

Run from the repository root with --live. Retrieval uses local cached models
only. No OCR, classification, routing or document analysis modules are imported.
The production run_real_rag function is compiled unchanged from its AST.
"""
import argparse
import ast
import asyncio
from dataclasses import replace
import json
import logging
import os
import re
from pathlib import Path
import time
import uuid

from dotenv import load_dotenv
from openai import AsyncOpenAI
from .evren_runtime import EvrenRequestPolicy, EvrenServiceError, complete_with_retry, httpx

ROOT = Path(__file__).resolve().parents[2]
QUESTION = "hırsızlık suçu cezası nedir?"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', required=True)
    parser.add_argument('--stream-only', action='store_true', help='Only retrieval plus a bounded diagnostic stream; UI streaming is unchanged.')
    parser.add_argument('--max-tokens', type=int, choices=(1536, 2048), default=None)
    args = parser.parse_args()
    load_dotenv(ROOT / '.env')
    # One HTTP attempt per comparison: avoid multiplying load during diagnosis.
    os.environ['EVREN_MAX_RETRIES'] = '0'
    output = ROOT / 'storage' / 'diagnostics' / ('evren-' + uuid.uuid4().hex[:12])
    output.mkdir(parents=True)
    logging.basicConfig(level=logging.WARNING)
    handler = logging.FileHandler(output / 'requests.log', encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(name)s %(message)s'))
    for name in ('evren-runtime', 'rag-service'):
        log = logging.getLogger(name)
        log.setLevel(logging.INFO)
        log.addHandler(handler)
    results = []

    def save(row):
        results.append(row)
        (output / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(row, ensure_ascii=False), flush=True)

    async def request(label, messages, *, source_count, max_tokens, budget=120):
        started = time.monotonic()
        phases = {}
        async def trace(name, info):
            # Never retain trace info: it can contain URLs, headers or bodies.
            if name.endswith(('.complete', '.failed')) and any(part in name for part in ('connect_tcp', 'start_tls', 'receive_response_headers')):
                phases[name] = round(time.monotonic() - started, 3)
        async def on_request(req):
            req.extensions['trace'] = trace
        policy = replace(EvrenRequestPolicy.from_env(), total_timeout_seconds=budget, max_retries=0)
        model = os.getenv('EVREN_MODEL', 'qwen3.8-flash-next')
        row = {'case': label, 'live': True, 'sources': source_count, 'max_tokens': max_tokens,
               'prompt_chars': sum(len(m['content']) for m in messages), 'thinking': False}
        try:
            async with httpx.AsyncClient(event_hooks={'request': [on_request]}) as transport:
                async with AsyncOpenAI(api_key=os.getenv('EVREN_API_KEY', ''), base_url=os.getenv('EVREN_BASE_URL', 'https://evren-llmapi.ssyz.org.tr/v1'), max_retries=0, http_client=transport) as client:
                    response = await complete_with_retry(client, policy=policy, operation='rag_answer' if label in {'retrieved', 'no_sources'} else 'probe', source_count=source_count,
                        model=model, messages=messages, max_tokens=max_tokens, temperature=0.0,
                        extra_body={'chat_template_kwargs': {'enable_thinking': False}})
            choice = response.choices[0]
            row.update(status='ok', finish_reason=choice.finish_reason,
                       input_tokens=getattr(response.usage, 'prompt_tokens', None), output_tokens=getattr(response.usage, 'completion_tokens', None),
                       report_sections=len(re.findall(r'^## .+$', choice.message.content or '', flags=re.MULTILINE)))
        except EvrenServiceError as error:
            row.update(status=error.code, http_status=error.status_code)
            causes = []
            current = error
            for _ in range(8):
                if current is None:
                    break
                causes.append(type(current).__name__)
                current = current.__cause__ or current.__context__
            row['error_types'] = causes
        except Exception as error:
            row.update(status='diagnostic_error', error_type=type(error).__name__)
        row.update(elapsed_seconds=round(time.monotonic() - started, 3), network_phases=phases)
        save(row)

    async def stream_request(messages, source_count, max_tokens):
        started = time.monotonic()
        first_token = None
        text = ''
        finish = None
        row = {'case': 'retrieved_stream', 'live': True, 'sources': source_count, 'max_tokens': max_tokens,
               'prompt_chars': sum(len(m['content']) for m in messages), 'thinking': False}
        try:
            async with asyncio.timeout(120):
                async with AsyncOpenAI(api_key=os.getenv('EVREN_API_KEY', ''), base_url=os.getenv('EVREN_BASE_URL', 'https://evren-llmapi.ssyz.org.tr/v1'), max_retries=0) as client:
                    stream = await complete_with_retry(client, policy=replace(EvrenRequestPolicy.from_env(), max_retries=0), operation='rag_answer', source_count=source_count,
                        model=os.getenv('EVREN_MODEL', 'qwen3.8-flash-next'), messages=messages, max_tokens=max_tokens, temperature=0.0, stream=True,
                        extra_body={'chat_template_kwargs': {'enable_thinking': False}})
                    try:
                        async for chunk in stream:
                            if chunk.choices:
                                content = chunk.choices[0].delta.content or ''
                                if content and first_token is None:
                                    first_token = round(time.monotonic() - started, 3)
                                text += content
                                finish = chunk.choices[0].finish_reason or finish
                    finally:
                        await stream.close()
            row.update(status='ok')
        except TimeoutError:
            row.update(status='timeout')
        except EvrenServiceError as error:
            row.update(status=error.code, http_status=error.status_code)
        except Exception as error:
            row.update(status='diagnostic_error', error_type=type(error).__name__)
        row.update(elapsed_seconds=round(time.monotonic() - started, 3), first_token_seconds=first_token,
                   output_chars=len(text), report_sections=len(re.findall(r'^## .+$', text, flags=re.MULTILINE)), finish_reason=finish)
        save(row)

    if not args.stream_only:
        asyncio.run(request('transport', [{'role': 'user', 'content': 'Yalnızca TAMAM yaz.'}], source_count=0, max_tokens=16, budget=20))
    print('Loading cached retrieval models; no OCR imports.', flush=True)
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    try:
        from . import rag_service as rag
        captured = {}
        def capture(question, documents, history=None, mode='citizen', report_profile='detailed'):
            captured.update(question=question, documents=documents, history=history, mode=mode, report_profile=report_profile)
            return ''
        tree = ast.parse((ROOT / 'orkestrasyon' / 'orchestrator.py').read_text(encoding='utf-8'))
        function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'run_real_rag')
        namespace = {'normalize_question': rag.normalize_question, 'retrieve_documents': rag.retrieve_documents, 'generate_answer': capture}
        started = time.monotonic()
        exec(compile(ast.Module(body=[function], type_ignores=[]), 'orchestrator.py', 'exec'), namespace)
        namespace['run_real_rag'](QUESTION, mode='expert', top_k=5, report_profile=rag.select_expert_profile(QUESTION))
        save({'case': 'retrieval_pipeline', 'live': True, 'elapsed_seconds': round(time.monotonic() - started, 3),
              'sources': len(captured.get('documents', []))})
        if not captured:
            print('No retrieved sources; production skips answer generation.', flush=True)
            return
        if args.stream_only:
            documents = captured['documents']
            context = rag._build_generation_context(documents, 'expert')
            messages = rag.build_messages(rag._build_guarded_question(captured['question'], documents, 'expert'), context, mode='expert', report_profile=captured['report_profile'])
            asyncio.run(stream_request(messages, len(documents), args.max_tokens or rag._get_expert_max_tokens()))
            return
        for label, documents in [('no_sources', []), ('retrieved', captured['documents'])]:
            context = rag._build_generation_context(documents, 'expert')
            messages = rag.build_messages(rag._build_guarded_question(captured['question'], documents, 'expert'), context, mode='expert', report_profile=captured['report_profile'])
            asyncio.run(request(label, messages, source_count=len(documents), max_tokens=args.max_tokens or rag._get_expert_max_tokens()))
    except Exception as error:
        save({'case': 'retrieval_setup', 'live': False, 'status': 'blocked', 'error_type': type(error).__name__})
    finally:
        print('Diagnostics: ' + str(output), flush=True)


if __name__ == '__main__':
    main()
