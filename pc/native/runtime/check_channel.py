"""Exercise the real helper against an independent aiortc peer, no STUN or external gateway."""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from pc import bridge_runtime, channel_peer, test_webrtc_transport, test_webrtc_bridge_integration


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    path = args.directory.resolve(strict=True)
    bridge_runtime.core = bridge_runtime.Library((args.runtime or path).resolve() / bridge_runtime.DLL)
    helper = (path / "starly_channel.exe").resolve(strict=True)
    peers = []

    def factory(session, handler, ice_servers=None, closed_handler=None):
        obj = channel_peer.ChannelPeer(session, handler, ice_servers or [], closed_handler, helper=helper)
        peers.append(obj)
        return obj

    class Lifetime(unittest.IsolatedAsyncioTestCase):
        async def test_rejects_malformed_session_and_media_before_start(self):
            with self.assertRaises(ValueError):
                factory('x'*32, None)
            obj = factory('a'*32, None)
            for sdp in ("", "m=video 9", "m=application 9\r\nm=audio 9"):
                with self.assertRaises(ValueError):
                    await obj.answer({"sdp":sdp,"type":"offer"},verified=True)
            self.assertIsNone(obj._child)
            await asyncio.gather(obj.close(), obj.close())

        async def test_cancel_while_starting_reaps_the_real_child_once(self):
            done = []
            started, release = asyncio.Event(), asyncio.Event()
            spawn = asyncio.create_subprocess_exec
            children = []

            async def delayed(*args, **kw):
                child = await spawn(*args, **kw)
                children.append(child)
                started.set()
                await release.wait()
                return child

            obj = factory("c"*32, None, closed_handler=done.append)
            with mock.patch.object(asyncio, "create_subprocess_exec", delayed):
                task = asyncio.create_task(obj.answer({"type":"offer","sdp":"m=application 7"},verified=True))
                try:
                    await asyncio.wait_for(started.wait(), 10)
                    task.cancel()
                    await asyncio.sleep(0)
                finally:
                    release.set()
                    await asyncio.gather(task, obj.close(), obj.close(), return_exceptions=True)
            self.assertTrue(task.cancelled())
            self.assertEqual(done, [obj])
            self.assertEqual(len(children), 1)
            self.assertIsNotNone(children[0].returncode)

        async def test_malformed_offer_no_leaked_process(self):
            done = []
            obj = factory('b'*32, None, closed_handler=done.append)
            with self.assertRaises(ValueError):
                await obj.answer({"type":"offer","sdp":"m=application 7"},verified=True)
            await asyncio.gather(obj.close(), obj.close())
            self.assertEqual(done, [obj])
            self.assertIsNotNone(obj._child.returncode)

    tests = unittest.TestSuite()
    tests.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(Lifetime))
    tests.addTest(test_webrtc_transport.WebRtcTransportTests("test_verified_ordered_read_and_write_rejection"))
    tests.addTests(unittest.defaultTestLoader.loadTestsFromModule(test_webrtc_bridge_integration))
    with mock.patch.object(channel_peer, "packaged_helper", return_value=helper), \
            mock.patch.object(test_webrtc_transport, "ReadOnlyWebRtcPeer", side_effect=factory):
        outcome = unittest.TextTestRunner(verbosity=2).run(tests)
    print(bridge_runtime.metrics)
    if not outcome.wasSuccessful() or outcome.skipped or bridge_runtime.metrics["rtc_answer"] != 2:
        return 1
    return int(any(obj._child and obj._child.returncode is None for obj in peers))


if __name__ == "__main__":
    raise SystemExit(main())
