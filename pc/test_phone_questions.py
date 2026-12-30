import asyncio
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from pc.codex_native_questions import NativeQuestionObserver
from pc.phone_question_hook import TOOL, handle, identify
from pc.phone_question_setup import configure


class PhoneFirstTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.jsonl"
        self.observer = NativeQuestionObserver(lambda _: self.path, Mock())
        self.observer._rpc = AsyncMock(side_effect=AssertionError("must not resume or steer"))
        self.observer.peer_online = True
        self.broker = self.observer.phone
        self.broker.endpoint = self.path.with_name("local.json")
        await self.broker.start()
        self.addAsyncCleanup(self.broker.close)
        self.event = {"session_id":"thread", "turn_id":"turn", "tool_use_id":"call_1",
                      "hook_event_name":"PreToolUse", "tool_name":TOOL,
                      "tool_input":{"questions":[{"title":"选颜色", "options":["蓝","绿"]}]}}
        self.answers = [{"questionId":"q0", "value":"蓝"}]
        self.write("function_call",name=TOOL,arguments=json.dumps(self.event["tool_input"]))

    def write(self, kind, **kw):
        row = {"type":"response_item", "timestamp":datetime.now(timezone.utc).isoformat(),
               "payload":{"type":kind, "call_id":"call_1", "turn_id":"turn", **kw}}
        with self.path.open("a", encoding="utf8") as f:
            f.write(json.dumps(row)+"\n")

    async def begin(self, adjustable=False):
        self.job = asyncio.create_task(asyncio.to_thread(handle, self.event, self.broker.endpoint,
                                                         adjustable=adjustable))
        async with asyncio.timeout(4):
            while not (forms := self.observer.snapshot()["questions"]):
                await asyncio.sleep(.01)
        self.assertTrue(forms[0]["phoneFirst"])
        self.assertFalse(self.observer.available)
        self.key = forms[0]["approvalId"]
        return self.key

    async def test_answer_exact_call_once_even_when_exclusive(self):
        key = await self.begin()
        self.broker.acknowledge(key)
        expiry = self.broker.pending[key].deadline
        self.broker.acknowledge(key)
        self.assertEqual(self.broker.pending[key].deadline,expiry)
        self.assertAlmostEqual(expiry-time.monotonic(),120,delta=1)
        submit = asyncio.create_task(self.observer.answer(key,self.answers))
        response = (await self.job)["hookSpecificOutput"]
        self.assertEqual(response["permissionDecision"],"deny")
        self.assertIn("蓝",response["permissionDecisionReason"])
        self.assertFalse(submit.done())
        with self.assertRaises(ValueError):
            await self.observer.answer(key,self.answers)
        self.write("function_call_output",output="Tool call blocked by PreToolUse hook: "+
                   response["permissionDecisionReason"]+". Tool: "+TOOL)
        self.assertTrue(await submit)
        self.assertFalse(self.broker.snapshot())
        self.observer._rpc.assert_not_awaited()

    async def test_wrong_reply_is_not_success(self):
        key = await self.begin()
        answer = asyncio.create_task(self.observer.answer(key,self.answers))
        await self.job
        self.write("function_call_output",output='{"accepted":true}')
        self.assertFalse(await answer)
        self.assertEqual(await asyncio.to_thread(handle,self.event,self.broker.endpoint),{})

    async def test_timeout_does_not_swallow_desktop_request(self):
        self.broker.wait = .08
        key = await self.begin()
        self.broker.acknowledge(key)
        self.assertEqual(await asyncio.wait_for(self.job,2),{})
        self.assertFalse(self.broker.snapshot())
        with self.assertRaises(ValueError):
            await self.observer.answer(key,self.answers)

    async def test_adjustable_wait_first_ack_and_single_use(self):
        key = await self.begin(True)
        self.assertEqual(self.broker.snapshot()[0]["waitToken"], "")
        self.assertFalse(self.broker.control(key, "", "desktop"))
        self.broker.acknowledge(key, 30)
        self.broker.acknowledge(key, 0)
        row = self.broker.snapshot()[0]
        self.assertAlmostEqual(row["waitRemainingMs"], 1800000, delta=1000)
        token = row["waitToken"]
        self.assertFalse(self.broker.control("other", token, "desktop"))
        self.assertTrue(self.broker.control(key, token, "extend"))
        self.assertFalse(self.broker.control(key, token, "extend"))
        self.assertFalse(self.broker.control(key, token, "desktop"))
        row = self.broker.snapshot()[0]
        self.assertAlmostEqual(row["waitRemainingMs"], 2100000, delta=1000)
        self.assertTrue(self.broker.control(key, row["waitToken"], "desktop"))
        self.assertFalse(self.broker.control(key, row["waitToken"], "desktop"))
        with self.assertRaises(ValueError):
            await self.observer.answer(key, self.answers)
        self.assertEqual(await self.job, {})
        self.observer._rpc.assert_not_awaited()

    async def test_always_wait_releases_when_offline(self):
        key = await self.begin(True)
        self.broker.acknowledge(key, 0)
        row = self.broker.snapshot()[0]
        self.assertEqual(row["waitRemainingMs"], -1)
        self.assertFalse(self.broker.control(key, row["waitToken"], "extend"))
        self.observer.peer_online = False
        self.assertEqual(await asyncio.wait_for(self.job, 2), {})
        self.assertFalse(self.broker.snapshot())

    async def test_legacy_helper_cannot_promise_long_wait(self):
        key = await self.begin()
        self.broker.acknowledge(key, 0)
        self.assertNotIn("waitToken", self.broker.snapshot()[0])
        self.assertAlmostEqual(self.broker.pending[key].deadline-time.monotonic(),120,delta=1)
        self.broker.release()
        self.assertEqual(await self.job, {})

    async def test_all_timed_presets(self):
        for minutes in (2, 5, 10, 30):
            with self.subTest(minutes=minutes):
                self.broker._seen.clear()
                key = await self.begin(True)
                self.broker.acknowledge(key, minutes)
                row = self.broker.snapshot()[0]
                self.assertAlmostEqual(row["waitRemainingMs"], minutes * 60000, delta=1000)
                self.assertTrue(self.broker.control(key, row["waitToken"], "desktop"))
                self.assertEqual(await self.job, {})

    def test_existing_fixed_timeout_registration_upgrades_in_place(self):
        path = self.path.with_name("hooks.json")
        helper = self.path.with_name("StarlyQuestion.exe")
        helper.touch()
        fixed = {"matcher":"^request_user_input_async$","hooks":[
            {"type":"command","command":str(helper),"timeout":140}]}
        unrelated = {"matcher":"^request_user_input_async$","hooks":[
            {"type":"command","command":"custom.exe","timeout":30}]}
        path.write_text(json.dumps({"hooks":{"PreToolUse":[fixed, unrelated]}}))
        self.assertTrue(configure(path, helper, True))
        groups = json.loads(path.read_bytes())["hooks"]["PreToolUse"]
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0], unrelated)
        self.assertIn("--phone-wait-v2", groups[1]["hooks"][0]["command"])

    async def test_bad_minutes_do_not_remove_timeout_and_expired_token_is_denied(self):
        key = await self.begin(True)
        self.broker.acknowledge(key, False)
        row = self.broker.snapshot()[0]
        self.assertAlmostEqual(row["waitRemainingMs"], 120000, delta=1000)
        self.broker.pending[key].deadline = time.monotonic()-1
        self.assertFalse(self.broker.control(key, row["waitToken"], "extend"))
        self.assertEqual(await self.job, {})

    async def test_no_delivery_falls_through(self):
        self.broker.handshake = .08
        await self.begin()
        self.assertEqual(await asyncio.wait_for(self.job,2),{})
        self.assertFalse(self.broker.snapshot())

    async def test_disable_releases_pending(self):
        await self.begin()
        self.observer.set_enabled(False)
        self.assertEqual(await asyncio.wait_for(self.job,2),{})

    async def test_moved_to_other_turn(self):
        key = await self.begin()
        self.write("message",turn_id="next",role="assistant",content=[])
        self.write("function_call",call_id="call_other",turn_id="next",name=TOOL,
                   arguments=json.dumps(self.event["tool_input"]))
        self.assertFalse(await self.observer.answer(key,self.answers))
        self.assertEqual(await self.job,{})

    async def test_reject_changed_id_and_title(self):
        for bad in ({"turn_id":"another"},{"tool_input":{"questions":[{"title":"different"}]}}):
            self.assertEqual(await asyncio.to_thread(handle,{**self.event,**bad},self.broker.endpoint),{})
        self.assertFalse(self.broker.snapshot())

    async def test_no_approval_or_secret(self):
        self.assertIsNone(identify({**self.event,"tool_name":"request_permissions"}))
        self.assertIsNone(identify({**self.event,"hook_event_name":"PermissionRequest"}))
        self.assertIsNone(identify({**self.event,"tool_input":{"questions":[{"title":"验证码"}]}}))
        self.event["tool_input"]["questions"][0]["title"]="允许执行吗？"
        self.write("function_call",name=TOOL,arguments=json.dumps(self.event["tool_input"]))
        self.assertEqual(await asyncio.to_thread(handle,self.event,self.broker.endpoint),{})

    async def test_unsafe_answer_does_not_claim_offer(self):
        key = await self.begin()
        with self.assertRaises(ValueError):
            await self.observer.answer(key,[{"questionId":"q0","value":"password"}])
        self.assertTrue(self.broker.snapshot())
        self.broker.release()
        self.assertEqual(await self.job,{})

    def test_install_remove_preserves_existing_hooks(self):
        path = self.path.with_name("hooks.json")
        helper = self.path.with_name("StarlyQuestion.exe")
        helper.touch()
        original = {"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[]}],"Stop":[]},"description":"keep"}
        path.write_text(json.dumps(original))
        self.assertTrue(configure(path,helper,True))
        registered = json.loads(path.read_bytes())['hooks']['PreToolUse'][-1]['hooks'][0]
        self.assertTrue(registered['command'].endswith(' --phone-wait-v2'))
        self.assertGreater(registered['timeout'], 1800)
        self.assertFalse(configure(path,helper,True))
        self.assertEqual(len(list(path.parent.glob("*.bak"))),1)
        self.assertTrue(configure(path,helper,False))
        self.assertEqual(json.loads(path.read_bytes()),original)
        path.write_bytes(b'{"hooks":{},"hooks":{}}')
        with self.assertRaises(ValueError):
            configure(path,helper,True)
        self.assertEqual(path.read_bytes(),b'{"hooks":{},"hooks":{}}')
