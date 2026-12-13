"""Structured provider calls with a request deadline and content-free timing."""

import asyncio
import logging
import os
import re
import threading
import time
import uuid

from openai import Timeout

from agents.mevzuat_rag.evren_runtime import current_pipeline_id, document_connection_timeout
from orkestrasyon.pipeline_telemetry import cancellable_call, check_cancellation, current_pipeline_trace


logger = logging.getLogger("evren-runtime")
_provider_loop = None
_provider_loop_lock = threading.Lock()


def _structured_provider_loop():
    # ChatOpenAI reuses async HTTP connections across requests. Their event loop
    # must outlive any single invocation, including timeouts.
    global _provider_loop
    with _provider_loop_lock:
        if _provider_loop is None:
            _provider_loop = asyncio.new_event_loop()
            threading.Thread(
                target=_provider_loop.run_forever, name="structured-llm-provider", daemon=True
            ).start()
        return _provider_loop


def bind_structured(llm_client, schema, *, timeout_seconds=None, document_request=False, **options):
    if timeout_seconds is not None:
        # Bind at the model before LangChain wraps it in an output parser.
        # Invocation kwargs do not reach the model in include_raw pipelines.
        options["timeout"] = Timeout(timeout_seconds, connect=min(10.0, timeout_seconds))
    elif document_request:
        # Override the shared client's read timeout for expert documents only.
        options["timeout"] = document_connection_timeout()
    return llm_client.with_structured_output(schema, **options)


def invoke_structured(runnable, messages, *, operation, timeout_seconds=None, max_tokens=None):
    request_id = uuid.uuid4().hex[:12]
    pipeline_id = current_pipeline_id()
    trace = current_pipeline_trace()
    started = time.monotonic()
    error_type = "none"
    upstream_status = None
    response = None
    prompt_chars = sum(len(msg.get("content", "") if isinstance(msg, dict) else msg.content) for msg in messages)
    try:
        check_cancellation()
        if timeout_seconds is None and trace is None:
            response = runnable.invoke(messages)
            return response

        async def request():
            async with asyncio.timeout(timeout_seconds):
                options = {"max_tokens": max_tokens} if max_tokens is not None else {}
                return await runnable.ainvoke(messages, **options)

        response = asyncio.run_coroutine_threadsafe(cancellable_call(request), _structured_provider_loop()).result()
        return response
    except Exception as error:
        error_type = type(error).__name__
        upstream_status = getattr(error, "status_code", None)
        raise
    finally:
        raw = response.get("raw") if isinstance(response, dict) else None
        usage = getattr(raw, "usage_metadata", None) or {}
        metadata = getattr(raw, "response_metadata", None) or {}
        model = metadata.get("model_name") or os.getenv("EVREN_MODEL", "qwen3.8-flash-next")
        model = model if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,100}", model) else "unknown"
        finish = metadata.get("finish_reason")
        finish = finish if finish in {"stop", "length", "content_filter", "tool_calls", "function_call"} else "unknown"
        logger.info(
            "structured_llm_call id=%s pipeline_id=%s operation=%s elapsed_ms=%d budget_seconds=%s "
            "error_type=%s request_id=%s model=%s prompt_chars=%d max_tokens=%s temperature=0.0 "
            "retries=0 input_tokens=%s output_tokens=%s finish_reason=%s upstream_status=%s",
            request_id, pipeline_id, operation, round((time.monotonic() - started) * 1000), timeout_seconds,
            error_type, trace.request_id if trace else "none", model, prompt_chars, max_tokens or "unknown",
            usage.get("input_tokens", "unknown"), usage.get("output_tokens", "unknown"), finish,
            upstream_status if isinstance(upstream_status, int) else "unknown",
        )
