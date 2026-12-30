from __future__ import annotations

import asyncio
import json
import random
import time
import uuid
import logging
import os
from pathlib import Path
from collections.abc import Awaitable, Callable
from typing import Any

import websockets

if __package__:
    from . import bridge_runtime, native_transport
else:
    import bridge_runtime
    import native_transport
from cryptography.exceptions import InvalidTag

try:
    from pc.gateway_crypto import (GatewayCrypto, ReplayMessageError, PeerKeyChangedError,
                                   UnknownPeerKeyError, DowngradeMessageError,
                                   MessageIdentityError, UnencryptedPayloadError)
    from pc.gateway_quarantine import GatewayQuarantine
except ImportError:
    from gateway_crypto import (GatewayCrypto, ReplayMessageError, PeerKeyChangedError,
                                UnknownPeerKeyError, DowngradeMessageError,
                                MessageIdentityError, UnencryptedPayloadError)
    from gateway_quarantine import GatewayQuarantine


JsonObject = dict[str, Any]
MAX_PENDING_SENDS = 256
MAX_PENDING_SEND_BYTES = 32 * 1024 * 1024
GATEWAY_WRITE_TIMEOUT = 20.0
PayloadHandler = Callable[[JsonObject, str], Awaitable[None]]
StateHandler = Callable[[bool, str], None]
SequenceHandler = Callable[[int], None]
SessionHandler = Callable[[str], None]
CredentialHandler = Callable[[str], None]
ControlHandler = Callable[[JsonObject], Awaitable[None]]


def wire_bytes(wire: str) -> int:
    """Base64/ASCII envelopes already have one byte per character."""
    return len(wire) if wire.isascii() else len(wire.encode("utf-8"))


class GatewayBridgeClient:
    """Persistent outbound connection from StarlyBridge to Starly Gateway."""

    def __init__(self, url: str, pairing_id: str, device_id: str, token: str,
                 payload_handler: PayloadHandler, state_handler: StateHandler,
                 last_received_seq: int = 0,
                 sequence_handler: SequenceHandler | None = None,
                 crypto: GatewayCrypto | None = None,
                 device_public_key: str = "", session_token: str = "",
                 session_handler: SessionHandler | None = None,
                 device_credential: str = "",
                 credential_handler: CredentialHandler | None = None,
                 control_handler: ControlHandler | None = None,
                 warning_handler: Callable[[str], None] | None = None,
                 quarantine_path: Path | None = None,
                 trust_initialized_handler: Callable[[], None] | None = None,
                 timing_handler: Callable[[str, float, int], None] | None = None) -> None:
        self.url = url
        self.pairing_id = pairing_id
        self.device_id = device_id
        self.token = token
        self.payload_handler = payload_handler
        self.state_handler = state_handler
        self.last_received_seq = max(0, last_received_seq)
        self.sequence_handler = sequence_handler
        self.crypto = crypto
        self.device_public_key = device_public_key
        self.session_token = session_token
        self.session_handler = session_handler
        self.device_credential = device_credential
        self.credential_handler = credential_handler
        self.control_handler = control_handler
        self.warning_handler = warning_handler
        self.trust_initialized_handler = trust_initialized_handler
        self.timing_handler = timing_handler
        self.quarantine = GatewayQuarantine(quarantine_path)
        self.connection: websockets.ClientConnection | None = None
        self._opening_connection: websockets.ClientConnection | None = None
        self.send_lock = asyncio.Lock()
        self.stop_event = asyncio.Event()
        self.supports_lan_pairing_invite = False
        self.pending_sends: dict[str, str] = {}
        self.pending_send_bytes = 0
        self.pending_send_targets: dict[str, str] = {}
        self.retry_task: asyncio.Task[None] | None = None
        self.delivery_lock = asyncio.Lock()
        self.send_window = 1
        self.inflight: dict[str, float] = {}
        self.bulk_ids: set[str] = set()
        self.window_changed = asyncio.Event()
        self.retry_not_before = 0.0
        self.send_tasks: set[asyncio.Task[None]] = set()
        self._send_scheduled = False
        self.device_management_lock = asyncio.Lock()
        self.device_list_waiter: asyncio.Future[set[str] | None] | None = None
        self.device_revocation_target = ""
        self._check_target_message_id = ""
        self.revoked_phone_ids: set[str] = set()

    @property
    def inflight_id(self) -> str:
        return next(iter(self.inflight), "")

    @inflight_id.setter
    def inflight_id(self, message_id: str) -> None:
        self.inflight.clear()
        if message_id:
            self.inflight[message_id] = time.monotonic()

    async def run(self) -> None:
        delay = 1.0
        while not self.stop_event.is_set():
            try:
                async with websockets.connect(
                    self.url, max_size=16 * 1024 * 1024,
                    ping_interval=20, ping_timeout=20,
                    **native_transport.options(client=True),
                ) as connection:
                    # The retry loop may still own unconfirmed frames. Don't
                    # expose this socket to it during the authentication exchange.
                    self._opening_connection = connection
                    if self.stop_event.is_set():
                        break
                    auth_message = {
                        "type": "gateway_auth",
                        "protocol": 1,
                        "role": "bridge",
                        "pairingId": self.pairing_id,
                        "deviceId": self.device_id,
                        "devicePublicKey": self.device_public_key,
                        "lastReceivedSeq": self.last_received_seq,
                    }
                    if self.session_token:
                        auth_message["sessionToken"] = self.session_token
                    elif self.device_credential:
                        auth_message["deviceCredential"] = self.device_credential
                    else:
                        auth_message["token"] = self.token
                    await connection.send(json.dumps(
                        auth_message, ensure_ascii=False, separators=(",", ":")))
                    raw_ready = await asyncio.wait_for(connection.recv(), timeout=10)
                    ready = json.loads(raw_ready) if isinstance(raw_ready, str) else {}
                    if ready.get("type") != "gateway_ready":
                        raise RuntimeError("Gateway rejected the bridge connection")
                    self.supports_lan_pairing_invite = ready.get("lanPairingInvite") is True
                    window = ready.get("orderedSendWindow")
                    self.send_window = min(5, max(1, window)) if type(window) is int else 1
                    if self.crypto and isinstance(ready.get("knownPeerDevices"), list):
                        for peer in ready["knownPeerDevices"]:
                            if not isinstance(peer, dict):
                                continue
                            try:
                                self.crypto.update_peer_public_keys([peer])
                            except (PeerKeyChangedError, UnknownPeerKeyError, ValueError):
                                self._warning("公网设备身份异常，已拒绝更新公钥；请核对设备并重新配对")
                        # Existing installations get a one-time TOFU migration.
                        # New devices after that require an explicit pairing.
                        if self.trust_initialized_handler and self.crypto.allow_new_peer_keys:
                            self.trust_initialized_handler()
                            self.crypto.allow_new_peer_keys = False
                    if self.control_handler:
                        await self.control_handler({
                            "type": "gateway_peer_snapshot",
                            "peerOnline": bool(ready.get("peerOnline", False)),
                            "peerDevices": ready.get("peerDevices", []),
                            "knownPeerDevices": ready.get("knownPeerDevices", []),
                        })
                    renewed_session = str(ready.get("sessionToken", ""))
                    if renewed_session:
                        self.session_token = renewed_session
                        if self.session_handler:
                            self.session_handler(renewed_session)
                    renewed_credential = str(ready.get("deviceCredential", ""))
                    if renewed_credential:
                        self.device_credential = renewed_credential
                        if self.credential_handler:
                            self.credential_handler(renewed_credential)
                    if self.stop_event.is_set():
                        break
                    self.connection = connection
                    self._opening_connection = None
                    delay = 1.0
                    self.state_handler(True, "公网 Gateway 已连接")
                    if (os.environ.get("STARLY_EXPERIMENTAL_WEBRTC") == "1" and
                            ready.get("turnEnabled") is True):
                        try:
                            await self.send_control({"type": "gateway_turn_request"})
                        except (OSError, RuntimeError, websockets.WebSocketException):
                            # TURN is optional; never break the existing relay.
                            pass
                    await self._resend_pending()
                    async for raw in connection:
                        await self._handle(raw)
                    # A normal WebSocket close (1000/1001) ends the iterator
                    # without raising. Clear the UI/peer state during backoff.
                    if not self.stop_event.is_set():
                        self.state_handler(False, "公网 Gateway 已断开，正在重连")
            except asyncio.CancelledError:
                raise
            except Exception as error:
                if self.stop_event.is_set():
                    break
                self.state_handler(False, f"公网 Gateway 已断开：{type(error).__name__}: {error}")
                # Only an explicit authentication rejection means a cached
                # session should be retired in favour of the device credential.
                # Congestion, transport loss and server restarts are retryable.
                rejected = (isinstance(error, websockets.ConnectionClosed) and
                            error.rcvd is not None and error.rcvd.code == 4001)
                if rejected and self.session_token:
                    self.session_token = ""
                    if self.session_handler:
                        self.session_handler("")
            finally:
                self.connection = None
                self._opening_connection = None
                waiter = self.device_list_waiter
                if waiter is not None and not waiter.done():
                    waiter.set_result(None)
                self.supports_lan_pairing_invite = False
                self.send_window = 1
                self._check_target_message_id = ""
                self.inflight_id = ""
            if self.stop_event.is_set():
                break
            wait = delay + random.random() * min(1.0, delay / 4)
            try:
                await asyncio.wait_for(self.stop_event.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass
            delay = min(delay * 2, 30.0)

    async def stop(self) -> None:
        self.stop_event.set()
        self.window_changed.set()
        retry_task = self.retry_task
        self.retry_task = None
        if retry_task is not None:
            retry_task.cancel()
            await asyncio.gather(retry_task, return_exceptions=True)
        tasks = list(self.send_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        connection = self.connection or self._opening_connection
        if connection is not None:
            await connection.close()

    async def send_payload(self, payload: JsonObject,
                           client_message_id: str = "",
                           target_device_id: str = "") -> int:
        if target_device_id in self.revoked_phone_ids:
            return 0
        client_message_id = client_message_id or f"bridge-{uuid.uuid4().hex}"
        if client_message_id in self.pending_sends:
            return 0
        if len(self.pending_sends) >= MAX_PENDING_SENDS:
            raise RuntimeError("公网发送队列已满，请等待同步恢复")
        started = time.monotonic()
        wire = None
        if bridge_runtime.core is not None and type(self.crypto) is GatewayCrypto:
            # Exactly one seal and one counter commit. Only the wire encoding
            # can fall back, before the frame enters the durable relay FIFO.
            header, sealed = self.crypto.seal(payload, target_device_id)
            wire = bridge_runtime.relay_wire(header, sealed, client_message_id, target_device_id)
            if wire is None:
                wire_payload = self.crypto.envelope(header, sealed)
        else:
            wire_payload = (self.crypto.encrypt(payload, target_device_id)
                            if self.crypto else payload)
        self._timing("gateway/encrypt", time.monotonic() - started)
        if wire is None:
            message = {
                "type": "gateway_send",
                "clientMessageId": client_message_id,
                "payload": wire_payload,
            }
            if target_device_id:
                message["targetDeviceId"] = target_device_id
            wire = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
        # Do not let a burst of image payloads retain unbounded ciphertext in
        # memory. Never evict an older unconfirmed frame to make room.
        wire_size = wire_bytes(wire)
        if self.pending_send_bytes + wire_size > MAX_PENDING_SEND_BYTES:
            raise RuntimeError("公网发送队列已满，请等待同步恢复")
        self.pending_sends[client_message_id] = wire
        if payload.get("type") == "codex_resource_chunk":
            self.bulk_ids.add(client_message_id)
        self.pending_send_bytes += wire_size
        if target_device_id:
            self.pending_send_targets[client_message_id] = target_device_id
        self._ensure_retry_task()
        self._kick_send()
        return wire_size

    async def send_control(self, message: JsonObject) -> None:
        connection = self.connection
        if connection is None:
            raise RuntimeError("Gateway is not connected")
        await self._send_wire(connection, json.dumps(
            message, ensure_ascii=False, separators=(",", ":")))

    async def revoke_phone(self, device_id: str) -> bool:
        """Confirm against the Gateway device list, not just a successful send."""
        async with self.device_management_lock:
            connection = self.connection
            if connection is None:
                raise RuntimeError("Gateway is not connected")
            self.device_revocation_target = device_id
            try:
                for command in ({"type": "gateway_device_revoke", "deviceId": device_id},
                                {"type": "gateway_device_list"}):
                    if self.connection is not connection:
                        return False
                    waiter: asyncio.Future[set[str] | None] = asyncio.get_running_loop().create_future()
                    self.device_list_waiter = waiter
                    try:
                        async with asyncio.timeout(5):
                            await self.send_control(command)
                            devices = await waiter
                    except TimeoutError:
                        continue
                    if devices is None:
                        return False
                    if device_id not in devices:
                        return True
                return False
            finally:
                self.device_list_waiter = None
                self.device_revocation_target = ""

    def _forget_pending(self, message_id: str) -> None:
        wire = self.pending_sends.pop(message_id, None)
        if wire is not None:
            self.pending_send_bytes -= wire_bytes(wire)
        self.pending_send_targets.pop(message_id, None)
        self.bulk_ids.discard(message_id)
        if self._check_target_message_id == message_id:
            self._check_target_message_id = ""
        self.inflight.pop(message_id, None)
        self.window_changed.set()

    def _mark_phone_revoked(self, device_id: str) -> None:
        self.revoked_phone_ids.add(device_id)
        for message_id, target in list(self.pending_send_targets.items()):
            if target == device_id:
                self._forget_pending(message_id)
        self._kick_send()

    async def wait_for_send_window(self, maximum: int = 4, timeout: float = 20.0) -> None:
        """Bound queued bulk frames so other task events can enter the FIFO."""
        deadline = time.monotonic() + timeout
        while len(self.pending_sends) >= maximum:
            if self.stop_event.is_set() or time.monotonic() >= deadline:
                raise RuntimeError("公网图片传输等待超时，请重试")
            self.window_changed.clear()
            try:
                await asyncio.wait_for(self.window_changed.wait(), min(0.25, max(0, deadline - time.monotonic())))
            except asyncio.TimeoutError:
                pass

    async def _handle(self, raw: str | bytes) -> None:
        if not isinstance(raw, str):
            return
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(message, dict):
            return
        if message.get("type") == "gateway_accepted":
            client_message_id = str(message.get("clientMessageId", ""))
            if client_message_id and client_message_id in self.inflight:
                sent_at = self.inflight[client_message_id]
                self._forget_pending(client_message_id)
                self._timing("gateway/accept", time.monotonic() - sent_at)
                for key, operation in (("gatewayWaitMs", "gateway/wait"),
                                       ("gatewayStoreMs", "gateway/store")):
                    try:
                        value = max(0.0, min(float(message.get(key, 0)), 60_000.0))
                    except (TypeError, ValueError):
                        value = 0.0
                    self._timing(operation, value / 1000.0)
                self._kick_send()
            return
        if message.get("type") == "gateway_error":
            error_id = str(message.get("clientMessageId", ""))
            is_limited = (message.get("code") == "rate_limited" or
                          "rate limit" in str(message.get("message", "")).lower())
            if is_limited and (not error_id or error_id in self.inflight):
                try:
                    retry_ms = max(100, min(int(message.get("retryAfterMs", 3000)), 60_000))
                except (TypeError, ValueError):
                    retry_ms = 3000
                self.retry_not_before = time.monotonic() + retry_ms / 1000.0
                self._warning("公网中继限速，消息将按顺序重试")
            elif (message.get("message") == "target device is not paired" and
                  self.pending_send_targets.get(error_id or self.inflight_id) and
                  (not error_id or error_id in self.inflight) and
                  self.connection is not None and not self.device_management_lock.locked()):
                # Older gateways don't attach a message ID to this error. Never
                # drop a frame on the error alone: ask for the full paired list,
                # not presence (an offline phone is still entitled to replay).
                self._check_target_message_id = error_id or self.inflight_id
                await self.send_control({"type": "gateway_device_list"})
            return
        message_type = str(message.get("type", ""))
        if message_type == "gateway_devices":
            devices = message.get("devices")
            waiter = self.device_list_waiter
            if (isinstance(devices, list) and all(
                    isinstance(item, dict) and isinstance(item.get("deviceId"), str)
                    and item["deviceId"].strip() and item.get("role", "phone") == "phone" for item in devices)):
                device_ids = {item["deviceId"] for item in devices}
                check = self._check_target_message_id
                self._check_target_message_id = ""
                if check and check in self.inflight:
                    target = self.pending_send_targets.get(check)
                    if target and target not in device_ids:
                        self._mark_phone_revoked(target)
                        self._warning("公网设备已不在配对列表，已停止向该设备投递积压消息")
                # A newly requested manual revoke may be queued behind the
                # read-only list query. Its own response must decide success.
                if not check and waiter is not None and not waiter.done():
                    target = self.device_revocation_target
                    if target and target not in device_ids:
                        self._mark_phone_revoked(target)
                    waiter.set_result(device_ids)
        if (message_type.startswith("gateway_pairing_") or
                message_type in ("gateway_presence", "gateway_devices",
                                 "gateway_turn_credentials", "gateway_turn_unavailable")):
            if self.control_handler:
                await self.control_handler(message)
            return
        if message.get("type") != "gateway_message":
            return
        payload = message.get("payload")
        if not isinstance(payload, dict):
            return
        try:
            seq = int(message.get("seq", 0))
        except (TypeError, ValueError):
            seq = 0
        if seq > 0 and seq <= self.last_received_seq:
            await self._ack(seq)
            return
        source_device_id = str(message.get("fromDeviceId", ""))
        if source_device_id in self.revoked_phone_ids:
            # The Gateway may still have deliveries buffered from before
            # revocation. Advance only the relay cursor; don't dispatch them.
            if seq > 0:
                if self.sequence_handler:
                    self.sequence_handler(seq)
                self.last_received_seq = seq
                await self._ack(seq)
            return
        source_public_key = str(message.get("fromDevicePublicKey", ""))
        try:
            if self.crypto and source_device_id and source_public_key:
                self.crypto.update_peer_public_keys([{
                    "deviceId": source_device_id, "publicKey": source_public_key,
                }])
            if self.crypto and self.crypto.private_key:
                if not source_device_id:
                    raise MessageIdentityError("Gateway sender is missing")
                if source_device_id not in self.crypto.peer_public_keys:
                    raise UnknownPeerKeyError("The device public key has not been approved")
            decrypt_started = time.monotonic()
            clear_payload = (self.crypto.decrypt(payload, expected_sender=source_device_id,
                                                 commit_counter=False)
                             if self.crypto else payload)
            self._timing("gateway/decrypt", time.monotonic() - decrypt_started)
        except ReplayMessageError:
            # The Gateway may assign a new relay sequence when it replays a
            # phone message that this bridge already authenticated and handled.
            # Acknowledge that relay sequence without executing the payload a
            # second time, otherwise reconnecting repeats the same cached item
            # forever and makes both devices appear offline.
            if seq > 0:
                if self.sequence_handler:
                    self.sequence_handler(seq)
                self.last_received_seq = seq
                await self._ack(seq)
            return
        except (InvalidTag, ValueError) as error:
            # A poisoned replay must never reach the application or advance
            # its authenticated sender counter. Persist ciphertext evidence
            # BEFORE consuming only the Gateway delivery sequence. The relay
            # ACK is not a successful Codex/business acknowledgement.
            if seq <= 0:
                raise ValueError("Cannot quarantine a delivery without a valid sequence")
            reason = type(error).__name__
            await asyncio.to_thread(self.quarantine.record, self.pairing_id, self.device_id,
                                    seq, source_device_id, payload, reason)
            self._warning(f"公网异常消息已隔离：seq={seq}，原因={reason}；未执行")
            if self.sequence_handler:
                self.sequence_handler(seq)
            self.last_received_seq = seq
            await self._ack(seq)
            return
        # Only durable, request-ID-deduplicated queue operations can safely
        # be retried if handling fails. For other operations preserve the
        # at-most-once boundary even though a crash can leave an uncertain result.
        defer_counter = (self.crypto is not None and
                         clear_payload.get("type") in ("codex_send", "codex_image_send") and
                         bool(str(clear_payload.get("id", ""))))
        if self.crypto and not defer_counter:
            self.crypto.commit_received(str(payload.get("senderDeviceId", "")), int(payload["counter"]))
        dispatch_started = time.monotonic()
        await self.payload_handler(clear_payload, source_device_id)
        self._timing("gateway/dispatch", time.monotonic() - dispatch_started)
        if self.crypto and defer_counter:
            self.crypto.commit_received(str(payload.get("senderDeviceId", "")), int(payload["counter"]))
        if seq > 0:
            if self.sequence_handler:
                self.sequence_handler(seq)
            self.last_received_seq = seq
            await self._ack(seq)

    def _warning(self, message: str) -> None:
        if self.warning_handler:
            self.warning_handler(message)
        else:
            logging.getLogger(__name__).warning(message)

    def _timing(self, operation: str, elapsed: float, size: int = 0) -> None:
        if self.timing_handler:
            self.timing_handler(operation, elapsed, size)

    async def _ack(self, seq: int) -> None:
        connection = self.connection
        if connection is None:
            return
        await self._send_wire(connection, json.dumps({
            "type": "gateway_ack", "seq": seq,
        }, separators=(",", ":")))

    async def _send_wire(self, connection: websockets.ClientConnection, wire: str) -> None:
        async with self.send_lock:
            if self.connection is not connection:
                raise RuntimeError("Gateway connection changed before send")
            try:
                async with asyncio.timeout(GATEWAY_WRITE_TIMEOUT):
                    await connection.send(wire)
            except TimeoutError:
                # A wedged drain can block pings and the ACK path as well.
                # Retire this transport only; keep the original wire and ID
                # for deduplicated delivery after the next gateway_ready.
                if self.connection is connection:
                    self.connection = None
                connection.transport.abort()
                raise

    async def _resend_pending(self) -> None:
        self.inflight_id = ""
        if not self.pending_sends:
            return
        self._ensure_retry_task()
        self._kick_send()

    def _kick_send(self) -> None:
        if (self.stop_event.is_set() or self.connection is None or self._send_scheduled or
                not self.bulk_ids.issuperset(self.inflight) or
                len(self.inflight) >= min(self.send_window, len(self.pending_sends)) or
                time.monotonic() < self.retry_not_before):
            return
        self._send_scheduled = True
        task = asyncio.create_task(self._send_next_pending())
        self.send_tasks.add(task)
        task.add_done_callback(self.send_tasks.discard)

    async def _send_next_pending(self) -> None:
        async with self.delivery_lock:
            # An ACK arriving before send() completes must be able to schedule
            # one successor. Don't enqueue a task for each waiting payload.
            self._send_scheduled = False
            connection = self.connection
            # Only pipeline on a gateway that guarantees sequential durable
            # admission and stops consuming the socket on a rejected frame.
            # Never sort encrypted packets: the phone checks monotonic counters.
            while (not self.stop_event.is_set() and connection is not None and connection is self.connection and
                   self.bulk_ids.issuperset(self.inflight) and len(self.inflight) < self.send_window and
                   time.monotonic() >= self.retry_not_before):
                message_id = next((key for key in self.pending_sends if key not in self.inflight), "")
                if not message_id:
                    return
                self.inflight[message_id] = time.monotonic()
                try:
                    await self._send_wire(connection, self.pending_sends[message_id])
                except (OSError, RuntimeError, websockets.ConnectionClosed):
                    self.inflight.pop(message_id, None)
                    return

    def _ensure_retry_task(self) -> None:
        if self.connection is None or self.stop_event.is_set():
            return
        if self.retry_task is None or self.retry_task.done():
            self.retry_task = asyncio.create_task(self._retry_pending_loop())

    async def _retry_pending_loop(self) -> None:
        cancelled = False
        try:
            while self.pending_sends and self.connection is not None and not self.stop_event.is_set():
                await asyncio.sleep(0.2)
                async with self.delivery_lock:
                    connection = self.connection
                    message_id = self.inflight_id
                    now = time.monotonic()
                    if (connection is not None and message_id in self.pending_sends and
                            now >= max(self.inflight[message_id] + 3.0, self.retry_not_before)):
                        try:
                            await self._send_wire(connection, self.pending_sends[message_id])
                            if message_id in self.inflight:
                                self.inflight[message_id] = now
                        except (OSError, RuntimeError, websockets.ConnectionClosed):
                            self.inflight.pop(message_id, None)
                self._kick_send()
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            self.retry_task = None
            if not cancelled and self.pending_sends and not self.stop_event.is_set():
                self._ensure_retry_task()


class GatewayRelayConnection:
    """BridgeServer-compatible response channel backed by Gateway."""

    def __init__(self, client: GatewayBridgeClient, target_device_id: str = "") -> None:
        self.client = client
        self.target_device_id = target_device_id
        self.remote_address = ("gateway", 0)

    async def send(self, raw: str) -> None:
        payload = json.loads(raw)
        await self.send_object(payload)

    async def send_object(self, payload: JsonObject) -> int:
        """Skip the local JSON round trip. Encryption and admission still happen once."""
        if not isinstance(payload, dict):
            raise RuntimeError("Bridge response must be a JSON object")
        if payload.get("type") == "codex_resource_chunk":
            await self.client.wait_for_send_window()
        # Every bridge -> phone relay needs its own transport identifier.  The
        # public Gateway only deduplicates and acknowledges messages that have
        # a clientMessageId; proactive Codex deltas/events normally do not have
        # an application-level id.  A target-specific generated id therefore
        # makes those pushes retryable without changing the phone protocol.
        relay_message_id = f"bridge-{uuid.uuid4().hex}"
        return await self.client.send_payload(
            payload, relay_message_id, self.target_device_id)
