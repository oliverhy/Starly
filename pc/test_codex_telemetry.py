import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from pc.codex_native_queue import CodexNativeQueueClient
from pc.codex_telemetry import (BridgeTelemetry, HostResourceSampler, queue_settings, read_task_telemetry,
                                with_applied_tier)
from pc.starly_bridge import BridgeServer, READ_MESSAGE_TYPES


THREAD = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OTHER = "ffffffff-bbbb-cccc-dddd-eeeeeeeeeeee"
STAMP = "2026-11-28T12:00:01Z"
START = 1795867200000


def record(kind, payload, timestamp=STAMP):
    return (json.dumps({"timestamp": timestamp, "type": kind, "payload": payload}) + "\n").encode()


def event(kind, **payload):
    return record("event_msg", {"type": kind, **payload})


def output(kind="AgentMessage", start=START, end=START + 1000):
    return event("item_completed", turn_id="turn", item={"type": kind},
                 started_at_ms=start, completed_at_ms=end)


def usage(response, incoming, outgoing, total_in=None, total_out=None, owner=THREAD):
    return record("token_usage_record", {
        "response_id": response, "thread_id": owner, "turn_id": "turn",
        "usage": {"input_tokens": incoming, "output_tokens": outgoing},
        "thread_token_usage": {
            "input_tokens": total_in if total_in is not None else incoming,
            "output_tokens": total_out if total_out is not None else outgoing,
            "cached_input_tokens": 313, "reasoning_output_tokens": 10,
        },
    })


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.path = self.home / "rollout.jsonl"

    def test_host_warmup_delta_and_cache(self):
        clock = iter((0.0, .4, 1.2, 2.4))
        counters = iter((((100, 200), (3200, 2400)), ((150, 400), (3200, 1600)),
                         ((130, 300), None)))
        sampler = HostResourceSampler(read=lambda: next(counters), clock=lambda: next(clock))
        warmup = sampler.sample()
        self.assertNotIn("cpuPercent", warmup)
        self.assertEqual(warmup["memoryPercent"], 25.0)
        self.assertEqual(sampler.sample(), warmup)
        self.assertEqual(sampler.sample()["cpuPercent"], 75.0)
        reset = sampler.sample()
        self.assertNotIn("cpuPercent", reset)
        self.assertNotIn("memoryPercent", reset)

    def test_cumulative_result_not_sum_of_snapshots_and_no_foreign_values(self):
        expected = usage("b", 100, 20, 520, 45)
        self.path.write_bytes(record("turn_context", {"turn_id": "turn", "model": "gpt-6-sol",
                                                        "effort": "high", "service_tier": "ultra_fast"}) +
                              output() + usage("a", 400, 25) + output() +
                              expected + expected + usage("foreign", 300, 40, owner=OTHER) +
                              event("token_count", info={"total_token_usage": {"input_tokens": 9999,
                                                                              "output_tokens": 999}}))
        metrics, settings = read_task_telemetry(THREAD, self.path, self.home)
        self.assertEqual(metrics["totalTokens"], 565)
        self.assertEqual(metrics["inputTokens"], 520)
        self.assertEqual(metrics["outputTokens"], 45)
        self.assertEqual(metrics["outputTokensPerSecond"], 20.0)
        self.assertEqual(settings, {"model": "gpt-6-sol", "effort": "high",
                                    "speedTier": "ultrafast", "source": "lastTurn", "turnId": "turn"})

    def test_unknown_rate_for_tool_wait_and_partial_line(self):
        self.path.write_bytes(output() + output("CommandExecution") + output() +
                              usage("a", 95, 20) + usage("b", 9000, 20)[:-7])
        metrics, _ = read_task_telemetry(THREAD, self.path, self.home)
        self.assertEqual(metrics["totalTokens"], 115)
        self.assertNotIn("outputTokensPerSecond", metrics)

    def test_read_only_database_fallback_is_only_total(self):
        with sqlite3.connect(self.home / "state_5.sqlite") as db:
            db.execute("CREATE TABLE threads (id TEXT, tokens_used INTEGER)")
            db.execute("INSERT INTO threads VALUES (?, ?)", (THREAD, 123456))
        db.close()
        metrics, _ = read_task_telemetry(THREAD, None, self.home)
        self.assertEqual(metrics, {"totalTokens": 123456, "usageSource": "local-db"})
        self.assertEqual(read_task_telemetry(OTHER, None, self.home)[0], {})

    def test_tiers_are_not_inferred_from_effort(self):
        self.assertEqual(queue_settings("gpt", "ultra", None, "daemon", tier_known=False)["speedTier"], "")
        self.assertEqual(queue_settings("gpt", "low", None, "daemon")["speedTier"], "standard")
        self.assertEqual(queue_settings("gpt", "high", "priority", "daemon")["speedTier"], "fast")

    def test_native_settings_readback_matches_owner_model_and_effort_not_last_turn(self):
        live = {"model": "sol", "effort": "low"}
        def checkpoint(owner, **fields):
            return event("thread_settings_applied", thread_id=owner,
                         thread_settings={"model": "sol", "reasoning_effort": "low", **fields})
        resolve = lambda _: self.path
        self.path.write_bytes(checkpoint(THREAD, service_tier="priority") +
                              checkpoint(OTHER, service_tier="ultrafast") +
                              record("turn_context", {**live, "service_tier": "default"}) +
                              checkpoint(THREAD, service_tier="default")[:-6])
        self.assertEqual(with_applied_tier(live, THREAD, resolve), {**live, "serviceTier": "priority"})
        for change in ({"model": "astra"}, {"effort": "max"}, {"serviceTier": "default"}):
            current = {**live, **change}
            self.assertEqual(with_applied_tier(current, THREAD, resolve), current)
        self.path.write_bytes(checkpoint(THREAD, service_tier="priority") + checkpoint(THREAD))
        self.assertEqual(with_applied_tier(live, THREAD, resolve), live)


class AsyncTelemetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_cold_read_is_shared_and_stale_probe_cannot_override_an_edit(self):
        native, desktop = AsyncMock(), AsyncMock()
        desktop.read_settings.return_value = {}
        ready, release = asyncio.Event(), asyncio.Event()

        async def old_probe(*_, **kwargs):
            ready.set()
            await release.wait()
            return {"model": "old", "effort": "low", "serviceTier": "priority"}

        native.read_settings.side_effect = old_probe
        telemetry = BridgeTelemetry(lambda _: None, native, desktop)
        self.addAsyncCleanup(telemetry.close)
        with patch.object(telemetry, "_read_local", return_value=({"totalTokens": 41}, {})) as read:
            first = asyncio.create_task(telemetry.snapshot(THREAD, True))
            second = asyncio.create_task(telemetry.snapshot(THREAD, True))
            await asyncio.wait_for(ready.wait(), 1)
            telemetry.settings_applied(THREAD, {"model": "new", "effort": "high",
                                                "serviceTier": "default", "temporary": True})
            release.set()
            a, b = await asyncio.gather(first, second)
            read.assert_called_once_with(THREAD)
            native.read_settings.assert_awaited_once()
            for reply in (a, b):
                self.assertEqual(reply["usage"]["totalTokens"], 41)
                self.assertEqual(reply["queueSettings"], {"model": "new", "effort": "high",
                                                          "speedTier": "standard", "source": "saved"})
            self.assertNotIn(OTHER, telemetry._live)

    async def test_slow_usage_cannot_stall_clearing_a_saved_speed_tier(self):
        native, desktop = AsyncMock(), AsyncMock()
        desktop.read_settings.return_value = {}
        native.read_settings.return_value = {"model":"sol", "effort":"low", "status":"notLoaded",
                                             "serviceTier":None}
        telemetry = BridgeTelemetry(lambda _:None, native, desktop)
        self.addAsyncCleanup(telemetry.close)
        telemetry._local[THREAD] = ({"totalTokens": 51}, {})
        telemetry.settings_applied(THREAD, {"model":"sol", "effort":"low", "serviceTier":"priority"})
        release = asyncio.Event()
        async def slow(_):
            await release.wait()
        with patch.object(telemetry, "_refresh_usage", slow), \
                patch("pc.codex_telemetry.with_applied_tier") as extra_probe:
            try:
                await telemetry.snapshot(THREAD, True)
                async with asyncio.timeout(2):
                    while telemetry._live[THREAD][1]["speedTier"]:
                        await asyncio.sleep(.005)
                self.assertFalse(telemetry._jobs[THREAD].done())
                self.assertEqual(telemetry._live[THREAD][1]["source"],"saved")
                extra_probe.assert_not_called()
            finally:
                release.set()
                await telemetry._jobs[THREAD]

    async def test_usage_only_request_can_be_upgraded_without_repeating_the_disk_read(self):
        native, desktop = AsyncMock(), AsyncMock()
        desktop.read_settings.return_value = {}
        native.read_settings.return_value = {"model":"sol", "effort":"low", "serviceTier":"priority"}
        telemetry = BridgeTelemetry(lambda _:None, native, desktop)
        self.addAsyncCleanup(telemetry.close)
        started, release = asyncio.Event(), asyncio.Event()
        async def read(_):
            started.set()
            await release.wait()
        with patch.object(telemetry, "_refresh_usage", side_effect=read) as usage:
            first = asyncio.create_task(telemetry.snapshot(THREAD))
            await asyncio.wait_for(started.wait(), 2)
            job = telemetry._jobs[THREAD]
            second = asyncio.create_task(telemetry.snapshot(THREAD, True))
            await asyncio.sleep(0)
            release.set()
            await asyncio.gather(first, second, job)
            usage.assert_awaited_once_with(THREAD)
            native.read_settings.assert_awaited_once()
            self.assertEqual(telemetry._live[THREAD][1]["speedTier"], "fast")
            self.assertFalse(telemetry._need_settings)

    async def test_warm_metrics_do_not_wait_for_slow_settings_and_refresh_continues(self):
        native, desktop = AsyncMock(), AsyncMock()
        desktop.read_settings.return_value = {}
        release = asyncio.Event()

        async def probe(*_, **kwargs):
            await release.wait()
            return {"model": "second", "effort": "high", "serviceTier": "priority"}

        native.read_settings.side_effect = probe
        telemetry = BridgeTelemetry(lambda _: None, native, desktop)
        self.addAsyncCleanup(telemetry.close)
        telemetry._local[THREAD] = ({"totalTokens": 10}, {})
        telemetry.settings_applied(THREAD, {"model": "first", "serviceTier": "default"})
        real_wait = asyncio.wait
        with patch.object(telemetry, "_read_local", return_value=({"totalTokens": 12}, {})), \
                patch("pc.codex_telemetry.asyncio.wait", wraps=real_wait) as wait:
            answer = await telemetry.snapshot(THREAD, True)
            self.assertLess(wait.call_args.kwargs["timeout"], .05)
            self.assertEqual(answer["queueSettings"]["model"], "first")
            release.set()
            await asyncio.wait_for(telemetry._jobs[THREAD], 1)
            self.assertEqual(telemetry._live[THREAD][1]["model"], "second")
            self.assertEqual(telemetry._local[THREAD][0]["totalTokens"], 12)

    async def test_native_reads_only_matching_loaded_thread(self):
        client = CodexNativeQueueClient(track_settings=True)
        client.request = AsyncMock(return_value={"thread": {
            "id": THREAD, "status": {"type": "idle"}, "model": "gpt-6-sol",
            "reasoningEffort": "high", "serviceTier": "priority",
        }})
        settings = await client.read_settings(THREAD)
        self.assertEqual(settings["serviceTier"], "priority")
        client.request.assert_awaited_once_with("thread/read", {"threadId": THREAD, "includeTurns": False})
        self.assertEqual(await client.read_settings(OTHER), {})
        client.request.return_value["thread"]["status"]["type"] = "notLoaded"
        self.assertEqual(await client.read_settings(THREAD), {})
        saved = await client.read_settings(THREAD, inspect_unloaded=True)
        self.assertEqual(saved.get("status"), "notLoaded")
        self.assertEqual(saved.get("model"), "gpt-6-sol")
        client.request.return_value["thread"]["canAcceptDirectInput"] = False
        self.assertEqual(await client.read_settings(THREAD, inspect_unloaded=True), {})

    async def test_saved_settings_are_not_mislabeled_as_live_or_as_previous_execution(self):
        native, desktop = AsyncMock(), AsyncMock()
        native.read_settings.return_value = {"model": "sol", "effort": "low",
                                             "status": "notLoaded", "serviceTier": "priority"}
        desktop.read_settings.return_value = {}
        telemetry = BridgeTelemetry(lambda _: None, native, desktop)
        self.addAsyncCleanup(telemetry.close)
        with patch.object(telemetry, "_read_local", return_value=({}, {"source": "lastTurn", "model": "old"})):
            saved = await telemetry.snapshot(THREAD, True)
            self.assertEqual(saved["queueSettings"], {"model": "sol", "effort": "low",
                                                       "source": "saved", "speedTier": "fast"})
            native.read_settings.return_value["serviceTier"] = None
            self.assertEqual((await telemetry.snapshot(THREAD, True))["queueSettings"]["speedTier"], "")

    async def test_live_settings_and_read_only_bridge_dispatch(self):
        native = AsyncMock()
        desktop = AsyncMock()
        native.read_settings.return_value = {"model": "gpt-native", "effort": "medium"}
        desktop.read_settings.return_value = {"model": "gpt-desktop", "effort": "high", "serviceTier": "ultrafast"}
        telemetry = BridgeTelemetry(lambda _thread: None, native, desktop)
        self.addAsyncCleanup(telemetry.close)
        current = {"source": "lastTurn", "turnId": "active-1", "model": "running", "effort": "low"}
        with patch.object(telemetry, "_read_local", return_value=({"totalTokens": 123}, current)):
            snapshot = await telemetry.snapshot(THREAD, True)
        self.assertEqual(snapshot["turnSettings"], current)
        self.assertEqual(snapshot["usage"]["totalTokens"], 123)
        self.assertEqual(snapshot["queueSettings"]["model"], "gpt-desktop")
        self.assertEqual(snapshot["queueSettings"]["speedTier"], "ultrafast")
        self.assertIn("codex_metrics_request", READ_MESSAGE_TYPES)
        bridge = object.__new__(BridgeServer)
        bridge.telemetry = AsyncMock()
        bridge.telemetry.snapshot.return_value = snapshot
        bridge._log_wire = lambda *_args: None
        bridge._send_json = AsyncMock()
        await bridge._handle_message("paired-peer", json.dumps({
            "type": "codex_metrics_request", "threadId": THREAD, "queueSettings": True, "id": "sample",
        }))
        bridge.telemetry.snapshot.assert_awaited_once_with(THREAD, True)
        bridge._send_json.assert_awaited_once_with("paired-peer", {"type": "codex_metrics", "id": "sample", **snapshot})


if __name__ == "__main__":
    unittest.main()
