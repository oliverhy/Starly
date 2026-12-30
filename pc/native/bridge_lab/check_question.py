"""Run against a manifested helper, using private fixtures and a loopback-only broker."""
import asyncio
import copy
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from pc import test_phone_questions as original
from pc.phone_question_hook import answer_reason, encode, identify, sign

EXE = Path(sys.argv[1]).resolve() if __name__ == "__main__" else None


def isolated(root):
    return {**os.environ, **dict.fromkeys(
        ["APPDATA","LOCALAPPDATA","USERPROFILE","HOME","TEMP","TMP","CODEX_HOME"],str(root)),
        "PYINSTALLER_RESET_ENVIRONMENT":"1"}


def invoke(root, event):
    p = subprocess.run([EXE], input=encode(event), cwd=root, env=isolated(root),
                       capture_output=True, check=True, timeout=12)
    assert not p.stderr, 'unexpected stderr'
    return json.loads(p.stdout)


class RustBroker(original.PhoneFirstTests):
    """Reuse the production observer, including the round-trip receipt test."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = self.path.parent / "StarlyBridge"
        await self.broker.close()
        self.broker.endpoint = folder / "phone-question.json"
        await self.broker.start()

    async def begin(self):
        self.job = asyncio.create_task(asyncio.to_thread(invoke, self.path.parent, self.event))
        async with asyncio.timeout(7):
            while not (forms := self.observer.snapshot()["questions"]):
                if self.job.done():
                    self.fail(f"unexpected early result {self.job.result()}")
                await asyncio.sleep(.01)
        self.key = forms[0]["approvalId"]
        self.assertTrue(forms[0]["phoneFirst"])
        return self.key

    async def test_executable_rejects_changed_form_or_call(self):
        for mismatch in ({"turn_id":"different"}, {"tool_use_id":"other"},
                         {"tool_input":{"questions":[{"title":"不同的问题"}]}}):
            self.assertEqual(await asyncio.to_thread(invoke,self.path.parent,{**self.event,**mismatch}),{})
        self.assertFalse(self.broker.snapshot())

    async def test_executable_rejects_sensitive_or_approval(self):
        for title in ("登录密码", "允许执行此命令吗？", "approval", "OTP"):
            event={**self.event,"tool_input":{"questions":[{"title":title}]}}
            self.assertEqual(await asyncio.to_thread(invoke,self.path.parent,event),{})
        self.assertFalse(self.broker.snapshot())


class Compatibility(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.endpoint = self.root / "StarlyBridge" / "phone-question.json"
        self.endpoint.parent.mkdir()
        self.event = {"session_id":"thread","turn_id":"turn","tool_use_id":"call1",
                      "hook_event_name":"PreToolUse","tool_name":"request_user_input_async",
                      "tool_input":{"questions":[{"title":'中文🙂 "A"'+chr(10)+'B', "options":["🟢","🔵"]},
                                                  {"title":"文字：写一句话"}]}}
        self.answers = {"q1":{"answers":['回复： 你说的 "A"']}, "q0":{"answers":["🔵"]}}

    def exchange(self, mode):
        key = os.urandom(32)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            listener.listen()
            listener.settimeout(6)
            self.endpoint.write_bytes(encode({"port":listener.getsockname()[1], "secret":key.hex()}))
            with subprocess.Popen([EXE], cwd=self.root, env=isolated(self.root),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
                p.stdin.write(encode(self.event))
                p.stdin.close()
                with listener.accept()[0] as client:
                    client.settimeout(3)
                    with client.makefile('rb') as stream:
                        request, proof = json.loads(stream.readline(1024))
                    nonce, thread, call, identity = request
                    self.assertEqual([thread,call,identity],["thread","call1",identify(self.event).public_id])
                    self.assertEqual(proof,sign(key,request))
                    self.assertNotIn("中文",str(request))
                    answers = copy.deepcopy(self.answers)
                    if mode == "partial":
                        del answers["q0"]
                    proof = sign(key,["stale" if mode == "stale" else nonce,identity,answers])
                    reply = encode([answers,proof])+b"\n"
                    if mode == "over":
                        client.sendall(b"x"*65536)
                    elif mode=="partial-line":
                        client.sendall(reply[:-1])
                    else:
                        client.sendall(reply[:7])
                        time.sleep(.01)
                        client.sendall(reply[7:])
                self.assertEqual(p.wait(timeout=4),0)
                self.assertFalse(p.stderr.read())
                return json.loads(p.stdout.read())

    def test_unicode_multiple_and_partial_packets(self):
        output=self.exchange('ok')["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"],"deny")
        self.assertEqual(output["permissionDecisionReason"], answer_reason(identify(self.event), self.answers))

    def test_fallback(self):
        for mode in ["partial","partial-line","over","stale"]:
            with self.subTest(mode=mode):
                self.assertEqual(self.exchange(mode),{})
        self.endpoint.write_text("{}")
        self.assertEqual(invoke(self.root,self.event),{})
        self.endpoint.unlink()
        self.assertEqual(invoke(self.root,self.event),{})


if __name__ == '__main__':
    if not EXE.is_file():
        raise SystemExit("expected the lab StarlyQuestion.exe")
    unittest.main(argv=[sys.argv[0]])
