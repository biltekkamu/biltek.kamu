"""Evren requests with content-free diagnostics and public errors.

The synchronous facade keeps existing RAG callers unchanged. Actual HTTP calls
use the async SDK so user cancellation can always stop a slow response.
Expert document generation has no elapsed-time or response-read deadline.
"""

import asyncio
from dataclasses import dataclass, replace
from contextlib import contextmanager
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
import json
import logging
from logging.handlers import RotatingFileHandler
import math
import os
import re
from pathlib import Path
import time
from types import SimpleNamespace
import uuid

import httpx
from orkestrasyon.pipeline_telemetry import cancellable_call, check_cancellation, current_pipeline_trace, remaining_pipeline_seconds
from openai import AsyncOpenAI, APIConnectionError, APIStatusError, APITimeoutError, Timeout

# The installed SDK 2.x uses httpx; SDK 3.x uses httpx2. Match the SDK's
# exported Timeout type so custom transports and raw streaming errors use
# the same HTTP implementation as that SDK, without pinning/downgrading it.
if not isinstance(httpx.Timeout(1.0), Timeout):
    import httpx2 as httpx


logger = logging.getLogger("evren-runtime")
_pipeline_id = ContextVar("evren_pipeline_id", default="none")


def current_pipeline_id():
    return _pipeline_id.get()


def configure_diagnostics(directory=None):
    """Persist only application-owned safe events, even if root logging is WARN."""
    directory = Path(directory) if directory is not None else Path(__file__).resolve().parents[2] / 'storage' / 'diagnostics'
    path = directory / 'evren_requests.log'
    targets = [logging.getLogger(name) for name in ('evren-runtime', 'biltek-api')]
    handler = next((h for target in targets for h in target.handlers if getattr(h, '_evren_diagnostics', False)), None)
    for target in targets:
        target.setLevel(logging.INFO)
    if handler is None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding='utf-8')
            handler._evren_diagnostics = True
            handler.setFormatter(logging.Formatter('%(asctime)s %(name)s %(message)s'))
        except OSError:
            logger.warning('evren_diagnostic_file_unavailable')
            return
    for target in targets:
        if handler not in target.handlers:
            target.addHandler(handler)


@contextmanager
def pipeline_context():
    trace = current_pipeline_trace()
    pipeline_id = trace.pipeline_id if trace else uuid.uuid4().hex[:12]
    token = _pipeline_id.set(pipeline_id)
    started = time.monotonic()
    logger.info('pipeline_start pipeline_id=%s', pipeline_id)
    try:
        yield pipeline_id
    finally:
        logger.info('pipeline_end pipeline_id=%s elapsed_ms=%d', pipeline_id, round((time.monotonic() - started) * 1000))
        _pipeline_id.reset(token)


class EvrenServiceError(Exception):
    def __init__(self, code, status_code, public_message, retry_after=None):
        super().__init__(public_message)
        self.code = code
        self.status_code = status_code
        self.public_message = public_message
        self.retry_after = retry_after


def _public_error(code, retry_after=None):
    status, message = {
        "timeout": (504, "Mevzuat yanıtı zamanında alınamadı. Lütfen daha sonra yeniden deneyin."),
        "rate_limit": (429, "Mevzuat hizmetinin istek sınırına ulaşıldı. Lütfen bir süre sonra yeniden deneyin."),
        "unavailable": (503, "Mevzuat hizmetine şu anda ulaşılamıyor. Lütfen daha sonra yeniden deneyin."),
        "rejected": (502, "Mevzuat hizmeti isteği işleyemedi. Lütfen daha sonra yeniden deneyin."),
        "incomplete": (502, "Hukuki rapor tamamlanamadı. Lütfen daha sonra yeniden deneyin."),
        "source_mismatch": (502, "Yanıtın hukuki dayanakları kaynaklarla doğrulanamadı. Lütfen sorunuzu netleştirerek yeniden deneyin."),
    }[code]
    return EvrenServiceError(code, status, message, retry_after)


def _env_number(name, default, minimum, maximum, integer=False):
    try:
        value = float(os.getenv(name, str(default)))
        if not math.isfinite(value) or (integer and not value.is_integer()):
            raise ValueError
    except ValueError:
        logger.warning("evren_config_invalid setting=%s default_used=true", name)
        return default
    value = max(minimum, min(maximum, value))
    return int(value) if integer else value


def expert_generation_timeout_seconds():
    return _env_number("EVREN_EXPERT_GENERATION_TIMEOUT_SECONDS", 180.0, 5.0, 300.0)


@dataclass(frozen=True)
class EvrenRequestPolicy:
    connect_timeout_seconds: float = 10.0
    request_timeout_seconds: float = 90.0
    total_timeout_seconds: float = 120.0
    max_retries: int = 1
    retry_delay_seconds: float = 0.5

    def __post_init__(self):
        for value in (self.connect_timeout_seconds, self.request_timeout_seconds, self.total_timeout_seconds):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("Evren timeout values must be positive and finite.")
        if not isinstance(self.max_retries, int) or not 0 <= self.max_retries <= 2:
            raise ValueError("Evren max_retries must be between zero and two.")
        if not math.isfinite(self.retry_delay_seconds) or not 0 <= self.retry_delay_seconds <= 5:
            raise ValueError("Evren retry delay must be between zero and five seconds.")

    @classmethod
    def from_env(cls):
        return cls(
            connect_timeout_seconds=_env_number("EVREN_CONNECT_TIMEOUT_SECONDS", 10.0, 0.1, 30.0),
            request_timeout_seconds=_env_number("EVREN_REQUEST_TIMEOUT_SECONDS", 90.0, 1.0, 180.0),
            total_timeout_seconds=_env_number("EVREN_TOTAL_TIMEOUT_SECONDS", 120.0, 1.0, 240.0),
            max_retries=_env_number("EVREN_MAX_RETRIES", 1, 0, 2, integer=True),
        )

    def generation_budget(self, operation: str) -> float | None:
        return None if operation == "document_legal" else self.total_timeout_seconds


def document_connection_timeout(policy=None):
    """Keep pool, connect and upload safeguards while waiting for the whole report."""
    policy = policy or EvrenRequestPolicy.from_env()
    return Timeout(
        None, connect=policy.connect_timeout_seconds,
        pool=policy.request_timeout_seconds, write=policy.request_timeout_seconds,
    )


def _retry_after(error):
    response = getattr(error, "response", None)
    if response is None:
        return None
    raw = response.headers.get("retry-after")
    try:
        delay = float(raw)
    except (TypeError, ValueError):
        try:
            delay = parsedate_to_datetime(raw).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            return None
    return max(0.0, delay) if math.isfinite(delay) else None


def _classify_error(error):
    if isinstance(error, (TimeoutError, APITimeoutError, httpx.TimeoutException)):
        return _public_error("timeout"), True
    if isinstance(error, (APIConnectionError, httpx.TransportError)):
        return _public_error("unavailable"), True
    if isinstance(error, APIStatusError):
        status = error.status_code
        retry_after = _retry_after(error)
        safe_delay = math.ceil(retry_after) if retry_after is not None and retry_after <= 86400 else None
        if status == 429:
            return _public_error("rate_limit", safe_delay), True
        if status == 408:
            return _public_error("timeout", safe_delay), True
        if status == 409 or status >= 500:
            return _public_error("unavailable", safe_delay), True
    return _public_error("rejected"), False


def _timeout_phase(error):
    current = error
    for _ in range(4):
        for kind, label in ((httpx.ConnectTimeout, "connect"), (httpx.ReadTimeout, "read"),
                            (httpx.WriteTimeout, "write"), (httpx.PoolTimeout, "pool")):
            if isinstance(current, kind):
                return label
        current = getattr(current, "__cause__", None)
        if current is None:
            break
    return "deadline" if isinstance(error, TimeoutError) else "unknown"


def _usage_count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _request_metrics(kwargs):
    messages = kwargs.get("messages") or []
    # Size is the UTF-8 JSON body size, not a token estimate or HTTP wire size.
    payload_bytes = len(json.dumps(kwargs, ensure_ascii=False, default=lambda _: "<value>").encode("utf-8"))
    content_chars = sum(len(item.get("content", "")) for item in messages if isinstance(item.get("content"), str))
    return len(messages), content_chars, payload_bytes


async def _request_with_retry(client, *, policy, operation, request_id, kwargs, deadline):
    for attempt in range(1, policy.max_retries + 2):
        check_cancellation()
        remaining = deadline - time.monotonic() if deadline is not None else None
        if remaining is not None and remaining <= 0:
            raise _public_error("timeout") from None
        attempt_started = time.monotonic()
        # Text reports can use the whole budget in a single attempt.
        # Uploaded documents have only the connection safeguards below.
        timeout = remaining
        if remaining is not None and operation not in {
            "rag_answer", "document_chunk", "document_chunk_validation", "document_synthesis", "document_report",
        }:
            timeout = min(policy.request_timeout_seconds, remaining)
        logger.info("evren_attempt_start id=%s operation=%s attempt=%d timeout_seconds=%s remaining_seconds=%s",
                    request_id, operation, attempt, timeout, remaining)
        try:
            options = document_connection_timeout(policy) if timeout is None else Timeout(
                timeout, connect=min(policy.connect_timeout_seconds, timeout)
            )
            # SDK retries are disabled: only this bounded loop may retry.
            configured = client.with_options(timeout=options, max_retries=0)
            async with asyncio.timeout(timeout):
                response = await configured.chat.completions.create(**kwargs)
            logger.info("evren_attempt id=%s operation=%s attempt=%d elapsed_ms=%d result=ok",
                        request_id, operation, attempt, round((time.monotonic() - attempt_started) * 1000))
            return response
        except (TimeoutError, APIConnectionError, APIStatusError, httpx.TransportError) as error:
            if operation == "document_legal" and isinstance(error, APIStatusError):
                from agents.document_limits import generation_failure
                reason = generation_failure(error)
                if reason == "context_limit":
                    raise EvrenServiceError(reason, 502, "Belge ve kaynaklar modelin bağlam sınırını aşıyor.") from None
                if reason == "output_limit":
                    raise EvrenServiceError(reason, 502, "Hukuki rapor modelin çıktı sınırında kesildi.") from None
            public, retryable = _classify_error(error)
            logger.warning("evren_attempt id=%s operation=%s attempt=%d elapsed_ms=%d result=%s timeout_phase=%s upstream_status=%s",
                           request_id, operation, attempt, round((time.monotonic() - attempt_started) * 1000), public.code,
                           _timeout_phase(error) if public.code == "timeout" else "none",
                           error.status_code if isinstance(error, APIStatusError) else None)
            if deadline is None or not retryable or attempt > policy.max_retries:
                raise public from None
            if isinstance(error, TimeoutError):
                # Our elapsed-time deadline already cancelled this attempt.
                # Replaying it wastes capacity and cannot resume its output.
                logger.warning("evren_retry_skipped id=%s reason=attempt_deadline", request_id)
                raise public from None
            retry_after = _retry_after(error)
            delay = retry_after if retry_after is not None else min(policy.retry_delay_seconds * 2 ** (attempt - 1), 5.0)
            # Never shorten a server's Retry-After or retry beyond our deadline.
            if delay >= deadline - time.monotonic():
                raise public from None
            logger.info("evren_retry_scheduled id=%s next_attempt=%d delay_seconds=%.3f remaining_seconds=%.3f",
                        request_id, attempt + 1, delay, max(0, deadline - time.monotonic()))
            await asyncio.sleep(delay)


def _log_parameters(request_id, policy, kwargs, operation, source_count=None):
    model = kwargs.get("model", "")
    safe_model = model if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", model) and not model.startswith("sk-") else "unknown"
    source_count = source_count if isinstance(source_count, int) and 0 <= source_count <= 100 else None
    temperature = kwargs.get("temperature")
    temperature = temperature if isinstance(temperature, (int, float)) else None
    thinking = (kwargs.get("extra_body") or {}).get("chat_template_kwargs", {}).get("enable_thinking")
    thinking = thinking if isinstance(thinking, bool) else None
    budget = policy.generation_budget(operation)
    logger.info("evren_parameters id=%s operation=%s model=%s sources=%s temperature=%s thinking=%s connect_seconds=%.2f attempt_seconds=%s total_seconds=%s prompt_tokens=unknown",
                request_id, operation, safe_model, source_count, temperature, thinking,
                policy.connect_timeout_seconds, budget if operation in {"rag_answer", "document_legal"} else policy.request_timeout_seconds, budget)


async def complete_with_retry(client, *, policy=None, operation="completion", source_count=None, **kwargs):
    policy = policy or EvrenRequestPolicy.from_env()
    started = time.monotonic()
    request_id = uuid.uuid4().hex[:12]
    count, chars, payload_bytes = _request_metrics(kwargs)
    # Operation labels are application-owned; never log model input, exception
    # strings/bodies, credentials, URLs, or provider response headers.
    operation = operation if operation in {
        "completion", "probe", "rag_answer", "document_legal", "document_chunk",
        "document_chunk_validation", "document_synthesis", "document_report", "query_transform", "history_compression",
    } else "completion"
    budget = policy.generation_budget(operation)
    _log_parameters(request_id, policy, kwargs, operation, source_count)
    logger.info('evren_correlation id=%s pipeline_id=%s operation=%s', request_id, _pipeline_id.get(), operation)
    logger.info("evren_request id=%s operation=%s stream=%s messages=%d content_chars=%d payload_bytes=%d max_tokens=%s max_retries=%d budget_seconds=%s",
                request_id, operation, str(bool(kwargs.get('stream'))).lower(), count, chars, payload_bytes, kwargs.get("max_tokens"), policy.max_retries, budget)
    try:
        async with asyncio.timeout(budget):
            result = await _request_with_retry(client, policy=policy, operation=operation, request_id=request_id,
                                               kwargs=kwargs, deadline=started + budget if budget is not None else None)
        if kwargs.get('stream'):
            logger.info('evren_stream_open id=%s elapsed_ms=%d phase=headers', request_id, round((time.monotonic() - started) * 1000))
            return result
        choice = result.choices[0] if getattr(result, "choices", None) else None
        reason = getattr(choice, "finish_reason", None)
        safe_reason = reason if reason in {"stop", "length", "content_filter", "tool_calls", "function_call"} else "unknown"
        usage = getattr(result, "usage", None)
        logger.info("evren_complete id=%s elapsed_ms=%d finish_reason=%s input_tokens=%s output_tokens=%s",
                    request_id, round((time.monotonic() - started) * 1000), safe_reason,
                    _usage_count(getattr(usage, "prompt_tokens", None)), _usage_count(getattr(usage, "completion_tokens", None)))
        return result
    except TimeoutError:
        logger.warning("evren_deadline id=%s pipeline_id=%s operation=%s result=timeout timeout_phase=total", request_id, _pipeline_id.get(), operation)
        raise _public_error("timeout") from None
    finally:
        logger.info("evren_request_end id=%s elapsed_ms=%d phase=%s", request_id, round((time.monotonic() - started) * 1000), 'headers' if kwargs.get('stream') else 'response')


async def _close_resources(client, stream=None):
    # Bounded cleanup must neither hide the public request error nor leave a
    # request waiting indefinitely after its generation deadline. At most one
    # additional second per resource is reserved for HTTP cleanup.
    for name, resource in (("stream", stream), ("client", client)):
        if resource is None:
            continue
        try:
            await asyncio.wait_for(resource.close(), timeout=1.0)
        except Exception:
            logger.warning("evren_cleanup_failed resource=%s", name)


class EvrenClient:
    """SDK-compatible surface for the existing synchronous RAG pipeline."""

    def __init__(self, *, api_key, base_url, policy=None):
        self._api_key = api_key
        self._base_url = base_url
        self.policy = policy or EvrenRequestPolicy.from_env()
        self.chat = SimpleNamespace(completions=self)

    def _request_policy(self, metadata):
        if metadata.get("operation") == "document_legal":
            return replace(self.policy, max_retries=0)
        trace = current_pipeline_trace()
        if trace and trace.mode == "expert":
            default_limit = metadata.get("remaining_budget_seconds")
            if metadata.get("operation") == "query_transform":
                default_limit = _env_number("EVREN_EXPERT_QUERY_TIMEOUT_SECONDS", 20.0, 1.0, 60.0)
            remaining = remaining_pipeline_seconds(default_limit)
            if remaining is not None and remaining <= 0:
                raise _public_error("timeout")
            if remaining is not None:
                metadata = {**metadata, "remaining_budget_seconds": remaining}
        if (remaining := metadata.get("remaining_budget_seconds")) is not None:
            expert_override = metadata.get("expert_budget") and (
                "EVREN_TOTAL_TIMEOUT_SECONDS" not in os.environ
                or "EVREN_EXPERT_GENERATION_TIMEOUT_SECONDS" in os.environ
            )
            return replace(
                self.policy, total_timeout_seconds=(
                    remaining if expert_override
                    else min(self.policy.total_timeout_seconds, remaining)
                ),
                max_retries=0,
            )
        return self.policy

    async def _complete(self, kwargs, metadata):
        check_cancellation()
        policy = self._request_policy(metadata)
        client = AsyncOpenAI(api_key=self._api_key, base_url=self._base_url, max_retries=0)
        try:
            return await cancellable_call(
                complete_with_retry, client, policy=policy,
                operation=metadata.get("operation", "completion"), source_count=metadata.get("sources"), **kwargs,
            )
        finally:
            await _close_resources(client)

    def create(self, **kwargs):
        metadata = kwargs.pop("_evren_metadata", {})
        if kwargs.get("stream"):
            return self._stream(kwargs, metadata)
        return asyncio.run(self._complete(kwargs, metadata))

    def _stream(self, kwargs, metadata):
        # Keep a single event loop for stream setup, reads, and cancellation.
        # Once any output is emitted we never retry or replay the request.
        policy = self._request_policy(metadata)
        started = time.monotonic()
        request_id = uuid.uuid4().hex[:12]
        count, chars, payload_bytes = _request_metrics(kwargs)
        operation = metadata.get("operation", "completion")
        if operation not in {"rag_answer", "document_legal"}:
            operation = "completion"
        budget = policy.generation_budget(operation)
        _log_parameters(request_id, policy, kwargs, operation, metadata.get("sources"))
        deadline = started + budget if budget is not None else None
        logger.info("evren_correlation id=%s pipeline_id=%s operation=%s", request_id, _pipeline_id.get(), operation)
        logger.info("evren_request id=%s operation=%s stream=true messages=%d content_chars=%d payload_bytes=%d max_tokens=%s max_retries=%d budget_seconds=%s",
                    request_id, operation, count, chars, payload_bytes, kwargs.get("max_tokens"), policy.max_retries, budget)
        with asyncio.Runner() as runner:
            client = AsyncOpenAI(api_key=self._api_key, base_url=self._base_url, max_retries=0)
            stream = None
            try:
                async def start():
                    async with asyncio.timeout(max(0, deadline - time.monotonic()) if deadline is not None else None):
                        return await _request_with_retry(client, policy=policy, operation=operation, request_id=request_id,
                                                         kwargs=kwargs, deadline=deadline)
                stream = runner.run(cancellable_call(start))
                iterator = stream.__aiter__()
                while True:
                    remaining = deadline - time.monotonic() if deadline is not None else None
                    if remaining is not None and remaining <= 0:
                        raise _public_error("timeout")
                    async def read_chunk():
                        timeout = min(policy.request_timeout_seconds, remaining) if remaining is not None else None
                        async with asyncio.timeout(timeout):
                            return await anext(iterator)
                    try:
                        chunk = runner.run(cancellable_call(read_chunk))
                    except StopAsyncIteration:
                        break
                    yield chunk
            except (TimeoutError, APIConnectionError, APIStatusError, httpx.TransportError) as error:
                public, _ = _classify_error(error)
                logger.warning("evren_stream_error id=%s result=%s timeout_phase=%s", request_id, public.code,
                               _timeout_phase(error) if public.code == "timeout" else "none")
                raise public from None
            finally:
                runner.run(_close_resources(client, stream))
                logger.info("evren_request_end id=%s elapsed_ms=%d", request_id, round((time.monotonic() - started) * 1000))
