"""Isolated local WebRTC DataChannel feasibility probe, not a production transport.

No STUN/TURN server, pairing data, task content, or user configuration is used.
Install aiortc separately and run this module explicitly; it is not started by Bridge.
"""
from __future__ import annotations

import asyncio
import os
import time


async def probe() -> dict[str, float | int]:
    try:
        from aiortc import RTCConfiguration, RTCPeerConnection
    except ImportError as error:
        raise RuntimeError("aiortc is required in an isolated test environment") from error
    configuration = RTCConfiguration(iceServers=[])
    offerer = RTCPeerConnection(configuration)
    answerer = RTCPeerConnection(configuration)
    opened = asyncio.Event()
    received = asyncio.Event()
    expected = os.urandom(16 * 1024)
    result: list[bytes] = []
    channel = offerer.createDataChannel("starly-local-probe", ordered=True)
    channel.on("open", lambda: opened.set())

    @answerer.on("datachannel")
    def on_data_channel(remote_channel):
        @remote_channel.on("message")
        def on_message(message):
            if isinstance(message, bytes):
                result.append(message)
                received.set()

    started = time.monotonic()
    try:
        await offerer.setLocalDescription(await offerer.createOffer())
        await answerer.setRemoteDescription(offerer.localDescription)
        await answerer.setLocalDescription(await answerer.createAnswer())
        await offerer.setRemoteDescription(answerer.localDescription)
        await asyncio.wait_for(opened.wait(), timeout=15)
        open_ms = (time.monotonic() - started) * 1000
        started = time.monotonic()
        channel.send(expected)
        await asyncio.wait_for(received.wait(), timeout=10)
        transfer_ms = (time.monotonic() - started) * 1000
        if result != [expected]:
            raise RuntimeError("DataChannel payload integrity check failed")
        return {"bytes": len(expected), "open_ms": round(open_ms, 1),
                "transfer_ms": round(transfer_ms, 1)}
    finally:
        await offerer.close()
        await answerer.close()


if __name__ == "__main__":
    print(asyncio.run(probe()))
