"""Request-local timings and deadlines without logging request or model content."""

import asyncio
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
import hmac
import logging
import math
import os
import re
import time
from threading import Lock
from uuid import uuid4


logger = logging.getLogger("biltek-pipeline")
_current_trace = ContextVar("biltek_pipeline_trace", default=None)
_MODES = {"citizen", "expert"}
_ROUTES = {"question", "document", "document_question", "invalid", "official_writing"}
_STATUSES = {"SUCCESS", "FAILED", "TIMEOUT", "SKIPPED", "FALLBACK", "CANCELLED"}


def _safe_code(value):
    if isinstance(value, str) and re.fullmatch(r"[a-z_]{1,48}", value):
        return value
    return "unknown"


def _error_kind(error):
    name = type(error).__name__
    return name if re.fullmatch(r"[A-Za-z_]{1,80}", name) else "unknown"


def _expert_pipeline_budget():
    default = 360.0
    try:
        seconds = float(os.getenv("BILTEK_EXPERT_PIPELINE_TIMEOUT_SECONDS", str(default)))
    except ValueError:
        seconds = default
    return min(600.0, max(5.0, seconds)) if math.isfinite(seconds) else default


@dataclass
class PipelineTrace:
    request_id: str = field(default_factory=lambda: uuid4().hex)
    pipeline_id: str = field(default_factory=lambda: uuid4().hex[:12])
    started: float = field(default_factory=time.perf_counter)
    mode: str = "unknown"
    route: str = "unknown"
    http_status: int | None = None
    deadline: float | None = None
    partial_reason: str | None = None
    failure_reason: str | None = None
    client_request_id: str | None = None
    stage: str = "Request Upload"
    agent: str = "orchestrator"
    cancelled_stage: str | None = None
    cancelled_agent: str | None = None
    finished: bool = False
    lock: Lock = field(default_factory=Lock, repr=False)
    cancel_callbacks: set = field(default_factory=set, repr=False)
    stages: list = field(default_factory=list)


@dataclass
class PipelineStep:
    stage: str
    started: float = field(default_factory=time.perf_counter)
    status: str = "SUCCESS"
    reason: str = "none"

    def finish(self, status, *, reason="none"):
        if status not in _STATUSES:
            raise ValueError("Unknown pipeline stage status")
        self.status = status
        self.reason = _safe_code(reason)


def current_pipeline_trace():
    return _current_trace.get()


def configure_pipeline(*, mode=None, route=None):
    trace = current_pipeline_trace()
    if trace is None:
        return
    if route in _ROUTES:
        trace.route = route
    if mode in _MODES:
        trace.mode = mode
    # A document follow-up can initially look like a plain question. Clear
    # any provisional deadline once the final route is known.
    trace.deadline = None
    if trace.mode == "expert" and trace.route not in {"unknown", "document", "document_question"}:
        trace.deadline = trace.started + _expert_pipeline_budget()
    logger.info(
        "pipeline_route request_id=%s pipeline_id=%s mode=%s route=%s budget_seconds=%s",
        trace.request_id, trace.pipeline_id, trace.mode, trace.route,
        round(trace.deadline - trace.started, 3) if trace.deadline is not None else None,
    )


def remaining_pipeline_seconds(cap=None, *, reserve=0):
    trace = current_pipeline_trace()
    if trace is None or trace.deadline is None:
        return cap
    remaining = max(0.0, trace.deadline - time.perf_counter() - reserve)
    return min(cap, remaining) if cap is not None else remaining


class PipelineCancelled(Exception):
    """The pipeline acknowledged cancellation and must discard its result."""


def check_cancellation():
    trace = current_pipeline_trace()
    if trace is not None and trace.cancelled_stage is not None:
        raise PipelineCancelled()


def finish_processing():
    """Commit the result only if cancellation did not win the race."""
    trace = current_pipeline_trace()
    if trace is not None:
        with trace.lock:
            check_cancellation()
            trace.finished = True


async def cancellable_call(call, *args, **kwargs):
    trace = current_pipeline_trace()
    if trace is None:
        return await call(*args, **kwargs)

    loop = asyncio.get_running_loop()
    task = asyncio.current_task()

    def cancel():
        loop.call_soon_threadsafe(task.cancel)

    with trace.lock:
        check_cancellation()
        trace.cancel_callbacks.add(cancel)
    try:
        result = await call(*args, **kwargs)
        check_cancellation()
        return result
    except asyncio.CancelledError:
        check_cancellation()
        raise
    finally:
        with trace.lock:
            trace.cancel_callbacks.discard(cancel)


_active_requests = {}


def _log_cancellation(trace, status):
    logger.info("%s | request_id=%s pipeline_id=%s stage=%s total_ms=%d", status,
                trace.request_id, trace.pipeline_id, trace.cancelled_stage,
                round((time.perf_counter() - trace.started) * 1000))


def _request_cancellation(trace, on_event, *, reason):
    with trace.lock:
        if trace.finished:
            return False
        if trace.cancelled_stage is None:
            trace.cancelled_stage = trace.stage
            trace.cancelled_agent = trace.agent
            _log_cancellation(trace, "CANCELLATION REQUESTED")
            on_event(trace.cancelled_agent, "cancellation_requested", reason, trace=trace)
            for cancel in trace.cancel_callbacks:
                cancel()
    return True


def cancel_active_request(client_request_id, secret, on_event):
    # Registry access is confined to the ASGI event loop. The trace lock
    # coordinates cancellation with worker threads and provider loops.
    entry = _active_requests.get(client_request_id)
    if entry is None or not secret or not hmac.compare_digest(entry[0], secret):
        return False
    return _request_cancellation(entry[1], on_event, reason="user_requested")


def mark_pipeline_partial(*, reason):
    trace = current_pipeline_trace()
    if trace is not None:
        trace.partial_reason = _safe_code(reason)


def mark_pipeline_failed(*, reason):
    trace = current_pipeline_trace()
    if trace is not None:
        trace.failure_reason = _safe_code(reason)


def _record_step(trace, step):
    elapsed_ms = round((time.perf_counter() - step.started) * 1000)
    trace.stages.append((step.stage, step.status, elapsed_ms, step.reason))
    logger.info(
        "[STEP] %s %s | request_id=%s pipeline_id=%s mode=%s route=%s elapsed_ms=%d reason=%s",
        step.stage, step.status, trace.request_id, trace.pipeline_id, trace.mode, trace.route, elapsed_ms, step.reason,
    )


@contextmanager
def pipeline_step(name):
    check_cancellation()
    step = PipelineStep(name)
    trace = current_pipeline_trace()
    if trace is not None:
        previous_stage = trace.stage
        trace.stage = name
        logger.info(
            "[STEP] %s START | request_id=%s pipeline_id=%s mode=%s route=%s",
            name, trace.request_id, trace.pipeline_id, trace.mode, trace.route,
        )
    try:
        check_cancellation()
        yield step
        check_cancellation()
    except PipelineCancelled:
        step.finish("CANCELLED", reason="cancellation")
        raise
    except Exception as error:
        if trace is not None and trace.cancelled_stage is not None:
            step.finish("CANCELLED", reason="cancellation")
            raise PipelineCancelled() from None
        timed_out = isinstance(error, TimeoutError) or getattr(error, "code", None) == "timeout"
        step.finish("TIMEOUT" if timed_out else "FAILED", reason="deadline" if timed_out else "exception")
        raise
    finally:
        if trace is not None:
            trace.stage = previous_stage
            _record_step(trace, step)


def skip_step(name, *, reason):
    trace = current_pipeline_trace()
    if trace is not None:
        step = PipelineStep(name)
        step.finish("SKIPPED", reason=reason)
        _record_step(trace, step)


def configure_terminal_logging():
    """Log safe pipeline and provider events even if the application root level is WARN."""
    for name in ("biltek-pipeline", "evren-runtime"):
        target = logging.getLogger(name)
        target.setLevel(logging.INFO)
        if not any(getattr(handler, "_biltek_terminal", False) for handler in target.handlers):
            handler = logging.StreamHandler()
            handler._biltek_terminal = True
            handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(message)s"))
            target.addHandler(handler)
        target.propagate = False


class PipelineTelemetryMiddleware:
    def __init__(self, app, on_event=None):
        self.app = app
        self.on_event = on_event or (lambda *args, **kwargs: None)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST" or scope.get("path") != "/process":
            return await self.app(scope, receive, send)

        trace = PipelineTrace()
        headers = dict(scope.get("headers", ()))
        client_id = headers.get(b"x-client-request-id", b"")
        secret = headers.get(b"x-cancellation-token", b"")
        registered = bool(re.fullmatch(rb"[0-9a-f]{32}", client_id) and re.fullmatch(rb"[0-9a-f]{32}", secret))
        if registered:
            trace.client_request_id = client_id.decode("ascii")
            if trace.client_request_id in _active_requests:
                await send({"type": "http.response.start", "status": 409, "headers": []})
                await send({"type": "http.response.body", "body": b""})
                return
            _active_requests[trace.client_request_id] = (secret, trace)
        token = _current_trace.set(trace)
        logger.info("[BILTEK KAMU] PIPELINE START | request_id=%s pipeline_id=%s", trace.request_id, trace.pipeline_id)

        watcher = None

        async def watch_disconnect():
            while (await receive())["type"] != "http.disconnect":
                pass
            _request_cancellation(trace, self.on_event, reason="client_disconnected")

        async def receive_upload():
            nonlocal watcher
            if watcher is not None:
                await watcher
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.disconnect":
                _request_cancellation(trace, self.on_event, reason="client_disconnected")
            elif message["type"] == "http.request" and not message.get("more_body"):
                watcher = asyncio.create_task(watch_disconnect())
            return message

        async def record_response(message):
            if message["type"] == "http.response.start":
                with trace.lock:
                    trace.finished = True
                trace.http_status = message["status"]
                headers = list(message.get("headers", ()))
                headers.append((b"x-request-id", trace.request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        error_kind = "none"
        try:
            return await self.app(scope, receive_upload, record_response)
        except BaseException as error:
            error_kind = _error_kind(error)
            raise
        finally:
            if watcher is not None:
                watcher.cancel()
                with suppress(asyncio.CancelledError):
                    await watcher
            if registered:
                _active_requests.pop(client_id.decode("ascii"), None)
            elapsed_ms = round((time.perf_counter() - trace.started) * 1000)
            if trace.cancelled_stage is not None:
                status = "CANCELLED"
                _log_cancellation(trace, status)
                self.on_event(trace.cancelled_agent, "cancelled", trace.cancelled_stage, trace=trace)
            elif trace.http_status == 504:
                status = "TIMEOUT"
            elif trace.failure_reason or trace.http_status is None or trace.http_status >= 400 or error_kind != "none":
                status = "FAILED"
            elif trace.partial_reason:
                status = "FALLBACK"
            else:
                status = "SUCCESS"
            stages = ",".join(f"{name}:{result}:{duration}ms" for name, result, duration, _ in trace.stages) or "none"
            logger.info(
                "TIMING SUMMARY | request_id=%s pipeline_id=%s mode=%s route=%s status=%s http_status=%s "
                "total_ms=%d reason=%s error_type=%s stages=%s",
                trace.request_id, trace.pipeline_id, trace.mode, trace.route, status, trace.http_status,
                elapsed_ms, trace.failure_reason or trace.partial_reason or "none", error_kind, stages,
            )
            _current_trace.reset(token)
