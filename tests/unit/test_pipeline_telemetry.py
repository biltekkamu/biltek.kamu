import asyncio
import unittest
from unittest.mock import patch

from agents.mevzuat_rag.evren_runtime import EvrenClient, EvrenRequestPolicy
from orkestrasyon.pipeline_telemetry import (
    PipelineCancelled, PipelineTelemetryMiddleware, cancel_active_request, cancellable_call,
    check_cancellation, configure_pipeline, current_pipeline_trace, finish_processing,
    mark_pipeline_partial, pipeline_step, remaining_pipeline_seconds, skip_step,
)


class PipelineTelemetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_expert_document_routes_clear_provisional_deadlines(self):
        async def app(scope, receive, send):
            for route in ("document", "document_question"):
                configure_pipeline(mode="expert", route="question")
                self.assertIsNotNone(remaining_pipeline_seconds())
                configure_pipeline(mode="expert", route=route)
                self.assertIsNone(remaining_pipeline_seconds())

        with patch.dict("os.environ", {"BILTEK_EXPERT_PIPELINE_TIMEOUT_SECONDS": "5"}):
            await PipelineTelemetryMiddleware(app)({"type": "http", "method": "POST", "path": "/process"}, None, None)

    async def test_parallel_requests_keep_distinct_ids_and_wire_status(self):
        async def app(scope, receive, send):
            configure_pipeline(mode="expert", route="document_question")
            trace = current_pipeline_trace()
            with pipeline_step("Document Retrieval"):
                await asyncio.sleep(0)
                self.assertIs(current_pipeline_trace(), trace)
            skip_step("Semantic Validation", reason="no_legal_report")
            if scope["status"] == 504:
                mark_pipeline_partial(reason="verified_partial")
            await send({"type": "http.response.start", "status": scope["status"]})

        async def request(status):
            async def send(message):
                events.append(message)
            events = []
            await PipelineTelemetryMiddleware(app)(
                {"type": "http", "method": "POST", "path": "/process", "status": status}, None, send,
            )
            return events[0]

        with self.assertLogs("biltek-pipeline", level="INFO") as captured:
            first, second = await asyncio.gather(request(200), request(504))
        self.assertEqual((first["status"], second["status"]), (200, 504))
        self.assertNotEqual(dict(first["headers"])[b"x-request-id"], dict(second["headers"])[b"x-request-id"])
        self.assertTrue(any("http_status=504" in line and "status=TIMEOUT" in line for line in captured.output))
        self.assertTrue(any("Semantic Validation SKIPPED" in line for line in captured.output))

    async def test_explicit_300_seconds_is_clipped_to_remaining_pipeline_budget(self):
        async def app(scope, receive, send):
            configure_pipeline(mode="expert", route="question")
            client = EvrenClient(api_key="not-used", base_url="https://offline.invalid",
                                 policy=EvrenRequestPolicy(total_timeout_seconds=120))
            configured = client._request_policy({"expert_budget": True, "remaining_budget_seconds": 300})
            self.assertGreater(configured.total_timeout_seconds, 299)
            self.assertEqual(configured.max_retries, 0)
            current_pipeline_trace().deadline -= 200
            bounded = client._request_policy({"expert_budget": True, "remaining_budget_seconds": 300})
            self.assertAlmostEqual(bounded.total_timeout_seconds, remaining_pipeline_seconds(), places=2)
            self.assertLess(bounded.total_timeout_seconds, 200)

        with patch.dict("os.environ", {"BILTEK_EXPERT_PIPELINE_TIMEOUT_SECONDS": "360",
                                       "EVREN_EXPERT_GENERATION_TIMEOUT_SECONDS": "300"}):
            await PipelineTelemetryMiddleware(app)({"type": "http", "method": "POST", "path": "/process"}, None, None)

    async def test_cancellation_is_scoped_and_confirmed_after_stage_exits(self):
        for stage in ("OCR / PDF Text Extraction", "Evrak Analysis", "Mevzuat Retrieval",
                      "RAG Answer Generation", "Unit Routing", "Semantic Validation"):
            with self.subTest(stage=stage):
                await self.assert_stage_cancelled(stage)

    async def assert_stage_cancelled(self, stage):
        started = asyncio.Event()
        unblock = asyncio.Event()
        events = []
        later_stages = []
        provider_closed = []

        def on_event(agent, status, task, *, trace):
            events.append((status, trace.cancelled_stage))

        async def blocking_work():
            started.set()
            try:
                await unblock.wait()
            finally:
                provider_closed.append(True)

        async def app(scope, receive, send):
            if scope.get("control"):
                finish_processing()
                await send({"type": "http.response.start", "status": 200})
                return
            try:
                with pipeline_step(stage):
                    if stage in {"Evrak Analysis", "RAG Answer Generation", "Semantic Validation"}:
                        await cancellable_call(blocking_work)
                    else:
                        started.set()
                        await unblock.wait()
                        check_cancellation()
                later_stages.append(True)
                finish_processing()
            except PipelineCancelled:
                await send({"type": "http.response.start", "status": 499})

        client_id, secret = "a" * 32, b"b" * 32
        service = PipelineTelemetryMiddleware(app, on_event=on_event)
        scope = {"type": "http", "method": "POST", "path": "/process"}

        async def run_request(headers=(), **extra):
            messages = []
            async def send(message):
                messages.append(message["status"])
            await service({**scope, "headers": headers, **extra}, None, send)
            return messages

        headers = [(b"x-client-request-id", client_id.encode()), (b"x-cancellation-token", secret)]
        task = asyncio.create_task(run_request(headers))
        await asyncio.wait_for(started.wait(), timeout=2)
        self.assertFalse(cancel_active_request(client_id, b"c" * 32, on_event))
        self.assertFalse(cancel_active_request("d" * 32, secret, on_event))
        self.assertTrue(cancel_active_request(client_id, secret, on_event))
        self.assertEqual(events, [("cancellation_requested", stage)])
        self.assertEqual(await run_request(control=True), [200])
        if stage in {"Evrak Analysis", "RAG Answer Generation", "Semantic Validation"}:
            self.assertEqual(await asyncio.wait_for(task, timeout=2), [499])
            self.assertEqual(provider_closed, [True])
        else:
            self.assertFalse(task.done())
            unblock.set()
            self.assertEqual(await task, [499])
        self.assertFalse(later_stages)
        self.assertEqual(events, [("cancellation_requested", stage), ("cancelled", stage)])
        self.assertFalse(cancel_active_request(client_id, secret, on_event))

    async def test_disconnect_cancels_an_active_provider_call(self):
        started = asyncio.Event()
        incoming = asyncio.Queue()
        await incoming.put({"type": "http.request", "more_body": False})
        response = []

        async def wait_for_provider():
            started.set()
            await asyncio.Future()

        async def app(scope, receive, send):
            await receive()
            with self.assertRaises(PipelineCancelled):
                with pipeline_step("RAG Answer Generation"):
                    await cancellable_call(wait_for_provider)

        service = PipelineTelemetryMiddleware(app, on_event=lambda *args, **kw: response.append(args[1]))
        scope = {"type": "http", "method": "POST", "path": "/process"}
        task = asyncio.create_task(service(scope, incoming.get, None))
        await asyncio.wait_for(started.wait(), timeout=2)
        await incoming.put({"type": "http.disconnect"})
        await asyncio.wait_for(task, timeout=2)
        self.assertEqual(response, ["cancellation_requested", "cancelled"])
