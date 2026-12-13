"""Offline SDK and deadline regression checks for the Evren transport wrapper.

Run with: python -m unittest discover -s tests/unit -p test_evren_runtime.py -v
No model, retrieval database, credentials, or external server is required.
"""

import asyncio
import json
import logging
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

from openai import AsyncOpenAI


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agents.mevzuat_rag import evren_runtime as runtime

# Match the installed OpenAI SDK's transport types (SDK 2: httpx; SDK 3: httpx2).
httpx = runtime.httpx


API_KEY = "sk-offline-secret-NEVER-LOG-123"
PRIVATE_INPUT = "private-user-document-NEVER-LOG-456"
PRIVATE_BODY = "private-upstream-error-NEVER-LOG-789"
MODEL = "offline-test-model"


def policy(**overrides):
    values = {
        "connect_timeout_seconds": 0.2,
        "request_timeout_seconds": 0.2,
        "total_timeout_seconds": 1.0,
        "max_retries": 1,
        "retry_delay_seconds": 0,
    }
    values.update(overrides)
    return runtime.EvrenRequestPolicy(**values)


def completion(request, content="Çevrimdışı yanıt"):
    return httpx.Response(200, request=request, json={
        "id": "chatcmpl-offline",
        "object": "chat.completion",
        "created": 1,
        "model": MODEL,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": content},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    })


def failure(request, status, *, headers=None):
    return httpx.Response(status, request=request, headers=headers, json={
        "error": {
            "message": f"{PRIVATE_BODY}; key={API_KEY}; input={PRIVATE_INPUT}",
            "type": "offline_error",
            "code": "upstream_private_code",
        },
    })


class EvrenRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, handler, *, request_policy=None, sdk_retries=0, operation="generation-test", **kwargs):
        http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        async with AsyncOpenAI(
            api_key=API_KEY,
            base_url="https://offline.invalid/v1",
            max_retries=sdk_retries,
            http_client=http_client,
        ) as client:
            return await runtime.complete_with_retry(
                client,
                policy=request_policy or policy(),
                operation=operation,
                model=MODEL,
                messages=[{"role": "user", "content": PRIVATE_INPUT}],
                max_tokens=32,
                **kwargs,
            )

    def assert_public_error(self, error, status, code):
        self.assertEqual(error.status_code, status)
        self.assertEqual(error.code, code)
        self.assertIsInstance(error.public_message, str)
        self.assertTrue(error.public_message.strip())
        for secret in (API_KEY, PRIVATE_INPUT, PRIVATE_BODY, "offline.invalid"):
            self.assertNotIn(secret, error.public_message)
            self.assertNotIn(secret, str(error))

    async def test_document_limit_errors_are_public_and_specific(self):
        for message, code in [("context_length_exceeded", "context_limit"), ("invalid max_tokens", "output_limit")]:
            def handler(request):
                return httpx.Response(400, request=request, json={"error": {"message": message + PRIVATE_BODY}})
            with self.assertRaises(runtime.EvrenServiceError) as raised:
                await self.call(handler, operation="document_legal")
            self.assert_public_error(raised.exception, 502, code)

    async def test_expert_uses_total_budget_without_replaying_a_deadline(self):
        attempts = 0
        async def handler(request):
            nonlocal attempts
            attempts += 1
            await asyncio.sleep(0.06)
            return completion(request)
        # Warm SDK preparation outside the measured short transport budget.
        await self.call(lambda request: completion(request), request_policy=policy(request_timeout_seconds=5, total_timeout_seconds=10))
        result = await self.call(handler, operation='rag_answer', request_policy=policy(request_timeout_seconds=0.02, total_timeout_seconds=0.3))
        self.assertEqual(result.choices[0].message.content, 'Çevrimdışı yanıt')
        self.assertEqual(attempts, 1)
        attempts = 0
        async def slow(request):
            nonlocal attempts
            attempts += 1
            await asyncio.sleep(5)
        with self.assertRaises(runtime.EvrenServiceError):
            await self.call(slow, request_policy=policy(request_timeout_seconds=0.2, total_timeout_seconds=1))
        self.assertEqual(attempts, 1)

    async def test_stream_headers_are_not_logged_as_a_completed_answer(self):
        with self.assertLogs(runtime.logger, level='INFO') as logs:
            stream = await self.call(lambda request: completion(request), stream=True,
                                     request_policy=policy(request_timeout_seconds=5, total_timeout_seconds=10))
            await stream.close()
        output = '\n'.join(logs.output)
        self.assertIn('evren_stream_open', output)
        self.assertIn('phase=headers', output)
        self.assertNotIn('evren_complete ', output)

    async def test_real_sdk_success_preserves_completion_and_request_payload(self):
        requests = []

        async def handler(request):
            requests.append(request)
            return completion(request)

        result = await self.call(handler, extra_body={"chat_template_kwargs": {"enable_thinking": False}})
        self.assertEqual(result.choices[0].message.content, "Çevrimdışı yanıt")
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].url.path, "/v1/chat/completions")
        body = json.loads(requests[0].content)
        self.assertEqual(body["messages"], [{"role": "user", "content": PRIVATE_INPUT}])
        self.assertEqual(body["model"], MODEL)
        self.assertEqual(body["max_tokens"], 32)
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})

    async def test_timeout_maps_to_504_without_exposing_sdk_exception(self):
        attempts = 0

        async def handler(request):
            nonlocal attempts
            attempts += 1
            raise httpx.ReadTimeout(f"{API_KEY} {PRIVATE_INPUT} {PRIVATE_BODY}", request=request)

        with self.assertRaises(runtime.EvrenServiceError) as caught:
            await self.call(handler, request_policy=policy(max_retries=0))
        self.assert_public_error(caught.exception, 504, "timeout")
        self.assertEqual(attempts, 1)

    async def test_rate_limit_preserves_public_429_and_retry_after(self):
        attempts = 0

        async def handler(request):
            nonlocal attempts
            attempts += 1
            return failure(request, 429, headers={"Retry-After": "2"})

        with self.assertRaises(runtime.EvrenServiceError) as caught:
            await self.call(handler, request_policy=policy(max_retries=0))
        self.assert_public_error(caught.exception, 429, "rate_limit")
        self.assertEqual(float(caught.exception.retry_after), 2.0)
        self.assertEqual(attempts, 1)

    async def test_transient_server_statuses_map_to_503_after_bounded_retries(self):
        for status in (500, 502, 503):
            with self.subTest(status=status):
                attempts = 0

                async def handler(request):
                    nonlocal attempts
                    attempts += 1
                    return failure(request, status)

                with self.assertRaises(runtime.EvrenServiceError) as caught:
                    await self.call(handler, request_policy=policy(max_retries=1))
                self.assert_public_error(caught.exception, 503, "unavailable")
                self.assertEqual(attempts, 2)

    async def test_invalid_400_request_is_never_retried(self):
        attempts = 0

        async def handler(request):
            nonlocal attempts
            attempts += 1
            return failure(request, 400)

        with self.assertRaises(runtime.EvrenServiceError) as caught:
            await self.call(handler, request_policy=policy(max_retries=2), sdk_retries=5)
        # The provider rejected the server's request; this is a public gateway
        # failure, not evidence that the user's own API request was malformed.
        self.assert_public_error(caught.exception, 502, "rejected")
        self.assertEqual(attempts, 1)

    async def test_transient_failure_can_recover_on_the_only_retry(self):
        attempts = 0

        async def handler(request):
            nonlocal attempts
            attempts += 1
            return failure(request, 502) if attempts == 1 else completion(request, "İkinci deneme")

        result = await self.call(handler)
        self.assertEqual(result.choices[0].message.content, "İkinci deneme")
        self.assertEqual(attempts, 2)

    async def test_sdk_internal_retries_do_not_multiply_runtime_attempts(self):
        attempts = 0

        async def handler(request):
            nonlocal attempts
            attempts += 1
            return failure(request, 503)

        with self.assertRaises(runtime.EvrenServiceError):
            await self.call(handler, request_policy=policy(max_retries=1), sdk_retries=5)
        self.assertEqual(attempts, 2)

    async def test_connect_error_is_classified_as_temporary_unavailability(self):
        async def handler(request):
            raise httpx.ConnectError(f"{PRIVATE_BODY} {API_KEY}", request=request)

        with self.assertRaises(runtime.EvrenServiceError) as caught:
            await self.call(handler, request_policy=policy(max_retries=0))
        self.assert_public_error(caught.exception, 503, "unavailable")

    async def test_actual_request_deadline_cancels_slow_async_transport(self):
        cancelled = asyncio.Event()
        entered = asyncio.Event()

        # The SDK performs some synchronous lazy initialization on its first
        # request. Warm that path outside the measured transport deadline.
        await self.call(lambda request: completion(request), request_policy=policy(
            request_timeout_seconds=5, total_timeout_seconds=10, max_retries=0,
        ))

        async def handler(request):
            try:
                entered.set()
                await asyncio.sleep(10)
                return completion(request)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        started = time.monotonic()
        with self.assertRaises(runtime.EvrenServiceError) as caught:
            await self.call(handler, request_policy=policy(
                request_timeout_seconds=0.2,
                total_timeout_seconds=1.0,
                max_retries=0,
            ))
        elapsed = time.monotonic() - started
        self.assert_public_error(caught.exception, 504, "timeout")
        self.assertTrue(entered.is_set())
        self.assertTrue(cancelled.is_set(), "Deadline must cancel the active transport, not abandon it")
        self.assertLess(elapsed, 1.5)

    async def test_total_deadline_bounds_request_even_when_attempt_timeout_is_longer(self):
        cancelled = asyncio.Event()
        entered = asyncio.Event()
        await self.call(lambda request: completion(request), request_policy=policy(
            request_timeout_seconds=5, total_timeout_seconds=10, max_retries=0,
        ))

        async def handler(request):
            try:
                entered.set()
                await asyncio.sleep(10)
                return completion(request)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        started = time.monotonic()
        with self.assertRaises(runtime.EvrenServiceError) as caught:
            await self.call(handler, request_policy=policy(
                request_timeout_seconds=5,
                total_timeout_seconds=0.2,
                max_retries=2,
            ))
        self.assert_public_error(caught.exception, 504, "timeout")
        self.assertTrue(entered.is_set())
        self.assertTrue(cancelled.is_set())
        self.assertLess(time.monotonic() - started, 1.5)

    async def test_backoff_larger_than_remaining_budget_prevents_late_retry(self):
        attempts = 0

        async def handler(request):
            nonlocal attempts
            attempts += 1
            return failure(request, 503)

        started = time.monotonic()
        with self.assertRaises(runtime.EvrenServiceError) as caught:
            await self.call(handler, request_policy=policy(
                total_timeout_seconds=0.5,
                retry_delay_seconds=2,
                max_retries=2,
            ))
        self.assert_public_error(caught.exception, 503, "unavailable")
        self.assertEqual(attempts, 1)
        self.assertLess(time.monotonic() - started, 1.0)

    async def test_caller_cancellation_is_not_retried_or_rewritten(self):
        attempts = 0
        entered = asyncio.Event()

        async def handler(request):
            nonlocal attempts
            attempts += 1
            entered.set()
            await asyncio.sleep(10)
            return completion(request)

        task = asyncio.create_task(self.call(handler))
        await asyncio.wait_for(entered.wait(), timeout=1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(attempts, 1)

    async def test_error_logs_never_contain_credentials_input_or_upstream_body(self):
        logger = getattr(runtime, "logger", logging.getLogger(runtime.__name__))

        async def handler(request):
            return failure(request, 503)

        with self.assertLogs(logger, level="WARNING") as captured:
            with self.assertRaises(runtime.EvrenServiceError):
                await self.call(handler, request_policy=policy(max_retries=1))
        output = "\n".join(captured.output)
        for secret in (API_KEY, PRIVATE_INPUT, PRIVATE_BODY, "upstream_private_code"):
            self.assertNotIn(secret, output)

    async def test_slow_cleanup_is_bounded_and_cannot_mask_original_public_error(self):
        class SlowStream:
            called = False
            cancelled = False

            async def close(self):
                self.called = True
                try:
                    await asyncio.sleep(10)
                except asyncio.CancelledError:
                    self.cancelled = True
                    raise

        class BrokenClient:
            called = False

            async def close(self):
                self.called = True
                raise RuntimeError(f"{API_KEY} {PRIVATE_BODY}")

        stream, client = SlowStream(), BrokenClient()
        original = runtime.EvrenServiceError("timeout", 504, "Güvenli hata mesajı")
        started = time.monotonic()
        with self.assertLogs(runtime.logger, level="WARNING") as captured:
            with self.assertRaises(runtime.EvrenServiceError) as caught:
                try:
                    raise original
                finally:
                    await asyncio.wait_for(runtime._close_resources(client, stream), timeout=2.5)
        self.assertIs(caught.exception, original)
        self.assertTrue(stream.called)
        self.assertTrue(stream.cancelled)
        self.assertTrue(client.called, "Client cleanup must still run after stream cleanup times out")
        self.assertLess(time.monotonic() - started, 2.5)
        for secret in (API_KEY, PRIVATE_BODY):
            self.assertNotIn(secret, "\n".join(captured.output))


class EvrenPolicyTests(unittest.TestCase):
    def test_environment_defaults_are_explicit_and_sdk_retries_are_bounded(self):
        with patch.dict(os.environ, {}, clear=True):
            value = runtime.EvrenRequestPolicy.from_env()
        self.assertEqual(value.connect_timeout_seconds, 10)
        self.assertEqual(value.request_timeout_seconds, 90)
        self.assertEqual(value.total_timeout_seconds, 120)
        self.assertEqual(value.max_retries, 1)

    def test_environment_extremes_are_clamped_to_documented_bounds(self):
        cases = [
            ({
                "EVREN_CONNECT_TIMEOUT_SECONDS": "0",
                "EVREN_REQUEST_TIMEOUT_SECONDS": "0",
                "EVREN_TOTAL_TIMEOUT_SECONDS": "0",
                "EVREN_MAX_RETRIES": "-50",
            }, (0.1, 1, 1, 0)),
            ({
                "EVREN_CONNECT_TIMEOUT_SECONDS": "999999",
                "EVREN_REQUEST_TIMEOUT_SECONDS": "999999",
                "EVREN_TOTAL_TIMEOUT_SECONDS": "999999",
                "EVREN_MAX_RETRIES": "999999",
            }, (30, 180, 240, 2)),
        ]
        for values, expected in cases:
            with self.subTest(values=values), patch.dict(os.environ, values, clear=True):
                actual = runtime.EvrenRequestPolicy.from_env()
                self.assertEqual((actual.connect_timeout_seconds, actual.request_timeout_seconds,
                                  actual.total_timeout_seconds, actual.max_retries), expected)

    def test_invalid_environment_uses_defaults_without_logging_raw_values(self):
        values = {
            "EVREN_CONNECT_TIMEOUT_SECONDS": API_KEY,
            "EVREN_REQUEST_TIMEOUT_SECONDS": "nan",
            "EVREN_TOTAL_TIMEOUT_SECONDS": "inf",
            "EVREN_MAX_RETRIES": "1.5",
        }
        with patch.dict(os.environ, values, clear=True), self.assertLogs(runtime.logger, level="WARNING") as captured:
            actual = runtime.EvrenRequestPolicy.from_env()
        self.assertEqual((actual.connect_timeout_seconds, actual.request_timeout_seconds,
                          actual.total_timeout_seconds, actual.max_retries), (10, 90, 120, 1))
        self.assertNotIn(API_KEY, "\n".join(captured.output))

    def test_direct_policy_rejects_unbounded_or_invalid_values(self):
        for values in (
            {"connect_timeout_seconds": 0},
            {"request_timeout_seconds": -1},
            {"total_timeout_seconds": float("nan")},
            {"total_timeout_seconds": float("inf")},
            {"max_retries": -1},
            {"max_retries": 3},
            {"max_retries": 1.5},
            {"retry_delay_seconds": -1},
            {"retry_delay_seconds": 6},
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                policy(**values)


def sse_chunk(content):
    data = {
        "id": "chatcmpl-offline-stream",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": MODEL,
        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
    }
    return f"data: {json.dumps(data)}\n\n".encode()


class EvrenStreamingTests(unittest.TestCase):
    def warm_sdk(self):
        async def warmup():
            http_client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: completion(request)))
            async with AsyncOpenAI(api_key=API_KEY, base_url="https://offline.invalid/v1", max_retries=0, http_client=http_client) as client:
                await client.chat.completions.create(model=MODEL, messages=[])
        asyncio.run(warmup())

    def facade(self, handler, request_policy):
        client = AsyncOpenAI(
            api_key=API_KEY,
            base_url="https://offline.invalid/v1",
            max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        facade = runtime.EvrenClient(api_key=API_KEY, base_url="https://offline.invalid/v1", policy=request_policy)
        return facade, client

    def test_expert_metadata_is_logged_but_never_sent_to_provider(self):
        self.warm_sdk()
        requests = []
        def handler(request):
            requests.append(json.loads(request.content))
            return completion(request)
        facade, client = self.facade(handler, policy(request_timeout_seconds=0.2, total_timeout_seconds=1))
        with patch.object(runtime, 'AsyncOpenAI', return_value=client), self.assertLogs(runtime.logger, level='INFO') as logs:
            facade.chat.completions.create(model=MODEL, messages=[{'role': 'user', 'content': PRIVATE_INPUT}],
                max_tokens=1536, temperature=0.0, _evren_metadata={'operation': 'rag_answer', 'sources': 5})
        self.assertNotIn('_evren_metadata', requests[0])
        output = '\n'.join(logs.output)
        self.assertIn('operation=rag_answer', output)
        self.assertIn('sources=5', output)
        self.assertIn('max_tokens=1536', output)
        self.assertIn('model=' + MODEL, output)
        self.assertIn('prompt_tokens=unknown', output)
        for private in (PRIVATE_INPUT, API_KEY, PRIVATE_BODY):
            self.assertNotIn(private, output)

    def test_document_legal_waits_for_response_beyond_non_document_deadlines(self):
        for streaming in (False, True):
            with self.subTest(streaming=streaming):
                async def handler(request):
                    options = request.extensions["timeout"]
                    self.assertIsNone(options["read"])
                    self.assertEqual(options["connect"], 0.2)
                    self.assertEqual(options["pool"], 0.01)
                    self.assertEqual(options["write"], 0.01)
                    await asyncio.sleep(0.04)
                    if streaming:
                        return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                              content=sse_chunk("ok") + b"data: [DONE]\n\n")
                    return completion(request, "ok")

                facade, client = self.facade(handler, policy(request_timeout_seconds=0.01, total_timeout_seconds=0.02))
                with patch.object(runtime, "AsyncOpenAI", return_value=client):
                    result = facade.create(model=MODEL, messages=[], stream=streaming,
                                           _evren_metadata={"operation": "document_legal"})
                    answer = list(result)[0].choices[0].delta.content if streaming else result.choices[0].message.content
                    self.assertEqual(answer, "ok")

    def test_document_legal_request_is_correlated_and_does_not_retry(self):
        self.warm_sdk()
        for streaming in (False, True):
            with self.subTest(streaming=streaming):
                requests = []

                def handler(request):
                    requests.append(json.loads(request.content))
                    return httpx.Response(503, request=request)

                facade, client = self.facade(handler, policy(total_timeout_seconds=15, max_retries=2))
                options = {
                    "model": MODEL,
                    "messages": [{"role": "user", "content": PRIVATE_INPUT}],
                    "stream": streaming,
                    "_evren_metadata": {"operation": "document_legal", "remaining_budget_seconds": 5},
                }
                with runtime.pipeline_context() as pipeline_id, patch.object(runtime, "AsyncOpenAI", return_value=client):
                    with self.assertLogs(runtime.logger, level="INFO") as captured:
                        with self.assertRaises(runtime.EvrenServiceError):
                            result = facade.create(**options)
                            if streaming:
                                list(result)
                self.assertEqual(len(requests), 1)
                self.assertNotIn("_evren_metadata", requests[0])
                log = "\n".join(captured.output)
                self.assertIn(f"pipeline_id={pipeline_id} operation=document_legal", log)
                self.assertIn("max_retries=0 budget_seconds=None", log)
                self.assertIn("evren_request_end", log)
                self.assertNotIn(PRIVATE_INPUT, log)

    def test_read_timeout_after_partial_stream_is_typed_and_never_replayed(self):
        self.warm_sdk()
        attempts = 0

        class PartialStream(httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                yield sse_chunk("İlk parça")
                raise httpx.ReadTimeout(f"{PRIVATE_BODY} {API_KEY}")

            async def aclose(self):
                self.closed = True

        body = PartialStream()

        async def handler(request):
            nonlocal attempts
            attempts += 1
            return httpx.Response(200, request=request, headers={"Content-Type": "text/event-stream"}, stream=body)

        facade, client = self.facade(handler, policy(max_retries=2))
        with patch.object(runtime, "AsyncOpenAI", return_value=client):
            stream = facade.chat.completions.create(model=MODEL, messages=[{"role": "user", "content": PRIVATE_INPUT}], stream=True)
            self.assertEqual(next(stream).choices[0].delta.content, "İlk parça")
            with self.assertLogs(runtime.logger, level="WARNING") as captured:
                with self.assertRaises(runtime.EvrenServiceError) as caught:
                    next(stream)
        self.assertEqual(caught.exception.status_code, 504)
        self.assertEqual(caught.exception.code, "timeout")
        self.assertEqual(attempts, 1)
        self.assertTrue(body.closed)
        self.assertTrue(client.is_closed())
        for secret in (API_KEY, PRIVATE_INPUT, PRIVATE_BODY):
            self.assertNotIn(secret, "\n".join(captured.output))

    def test_total_stream_deadline_cancels_active_read_and_closes_resources(self):
        # Warm the SDK before a small transport deadline is measured.
        self.warm_sdk()
        attempts = 0

        class SlowStream(httpx.AsyncByteStream):
            closed = False
            cancelled = False

            async def __aiter__(self):
                yield sse_chunk("İlk parça")
                try:
                    await asyncio.sleep(10)
                    yield sse_chunk("Geç parça")
                except asyncio.CancelledError:
                    self.cancelled = True
                    raise

            async def aclose(self):
                self.closed = True

        body = SlowStream()

        async def handler(request):
            nonlocal attempts
            attempts += 1
            return httpx.Response(200, request=request, headers={"Content-Type": "text/event-stream"}, stream=body)

        facade, client = self.facade(handler, policy(request_timeout_seconds=5, total_timeout_seconds=0.08, max_retries=2))
        started = time.monotonic()
        with patch.object(runtime, "AsyncOpenAI", return_value=client):
            stream = facade.chat.completions.create(model=MODEL, messages=[], stream=True)
            self.assertEqual(next(stream).choices[0].delta.content, "İlk parça")
            with self.assertRaises(runtime.EvrenServiceError) as caught:
                next(stream)
        self.assertEqual(caught.exception.status_code, 504)
        self.assertTrue(body.cancelled)
        self.assertTrue(body.closed)
        self.assertTrue(client.is_closed())
        self.assertEqual(attempts, 1)
        self.assertLess(time.monotonic() - started, 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
