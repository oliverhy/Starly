from __future__ import annotations

import base64
import hashlib
import unittest
from unittest import mock

from pc.gateway_crypto import (GatewayCrypto, derive_pairing_key, generate_device_identity,
                               device_key_fingerprint, PeerKeyChangedError,
                               UnknownPeerKeyError, DowngradeMessageError,
                               MessageIdentityError)


TOKEN = "crypto-test-token-with-at-least-32-characters"


def crypto_pair() -> tuple[GatewayCrypto, GatewayCrypto]:
    phone_private, phone_public = generate_device_identity()
    pc_private, pc_public = generate_device_identity()
    phone = GatewayCrypto(TOKEN, "pair-1", "phone-1", private_key=phone_private,
                          peer_public_keys={"pc-1": pc_public})
    bridge = GatewayCrypto(TOKEN, "pair-1", "pc-1", private_key=pc_private,
                           peer_public_keys={"phone-1": phone_public})
    return phone, bridge


class GatewayCryptoTests(unittest.TestCase):
    def test_round_trip_and_replay_rejection(self) -> None:
        phone, bridge = crypto_pair()
        encrypted = phone.encrypt({"type": "ping", "text": "private task"}, "pc-1")
        self.assertEqual(encrypted["version"], 2)
        self.assertNotIn("private task", str(encrypted))
        self.assertEqual(bridge.decrypt(encrypted)["text"], "private task")
        with self.assertRaisesRegex(ValueError, "replayed"):
            bridge.decrypt(encrypted)

    def test_tampering_is_rejected(self) -> None:
        phone, bridge = crypto_pair()
        encrypted = phone.encrypt({"type": "ping"}, "pc-1")
        encrypted["counter"] = 2
        with self.assertRaises(Exception):
            bridge.decrypt(encrypted)

    def test_pairing_and_token_are_domain_separated(self) -> None:
        self.assertNotEqual(
            derive_pairing_key(TOKEN, "pair-1"),
            derive_pairing_key(TOKEN, "pair-2"),
        )

    def test_public_key_fingerprint_is_stable_and_validates_key_type(self) -> None:
        _, public = generate_device_identity()
        expected = hashlib.sha256(base64.b64decode(public)).hexdigest()[:16].upper()
        self.assertEqual(device_key_fingerprint(public).replace(" ", ""), expected)
        with self.assertRaises(ValueError):
            device_key_fingerprint(base64.b64encode(b"not-an-x25519-key").decode())

    def test_pinned_key_cannot_be_silently_replaced_or_added(self) -> None:
        private, public = generate_device_identity()
        _, changed = generate_device_identity()
        saved = []
        bridge = GatewayCrypto(TOKEN, "pair-1", "pc", private_key=private,
                               peer_public_keys={"phone": public},
                               peer_key_handler=lambda *args: saved.append(args),
                               allow_new_peer_keys=False)
        bridge.update_peer_public_keys([{"deviceId": "phone", "publicKey": public}])
        with self.assertRaises(PeerKeyChangedError):
            bridge.update_peer_public_keys([{"deviceId": "phone", "publicKey": changed}])
        with self.assertRaises(UnknownPeerKeyError):
            bridge.update_peer_public_keys([{"deviceId": "new", "publicKey": changed}])
        bridge.pin_peer_public_key("new", changed, approved=True)
        self.assertEqual(saved, [("new", changed)])
        self.assertEqual(bridge.peer_public_keys["phone"], public)

    def test_failed_pin_persistence_does_not_trust_key_in_memory(self) -> None:
        private, _ = generate_device_identity()
        _, public = generate_device_identity()
        def fail_save(*_args):
            raise OSError("cannot persist trust")
        bridge = GatewayCrypto(TOKEN, "pair-1", "pc", private_key=private,
                               peer_key_handler=fail_save)
        with self.assertRaises(OSError):
            bridge.pin_peer_public_key("phone", public, approved=True)
        self.assertNotIn("phone", bridge.peer_public_keys)

    def test_failed_counter_persistence_does_not_mark_message_as_seen(self) -> None:
        phone, bridge = crypto_pair()
        envelope = phone.encrypt({"type": "ping"}, "pc-1")
        def fail_save(*_args):
            raise OSError("cannot persist counter")
        bridge.receive_counter_handler = fail_save
        with self.assertRaises(OSError):
            bridge.decrypt(envelope)
        self.assertEqual(bridge.received_counters, {})
        bridge.receive_counter_handler = None
        self.assertEqual(bridge.decrypt(envelope)["type"], "ping")

    def test_modern_identity_rejects_legacy_downgrade_and_sender_mismatch(self) -> None:
        phone, bridge = crypto_pair()
        legacy = GatewayCrypto(TOKEN, "pair-1", "phone-1")
        with self.assertRaises(DowngradeMessageError):
            bridge.decrypt(legacy.encrypt({"type": "ping"}), expected_sender="phone-1")
        modern = phone.encrypt({"type": "ping"}, "pc-1")
        with self.assertRaises(MessageIdentityError):
            bridge.decrypt(modern, expected_sender="somebody-else")
        self.assertEqual(bridge.decrypt(modern, expected_sender="phone-1")["type"], "ping")

    def test_derived_key_cache_respects_peer_removal_and_replacement(self) -> None:
        phone, bridge = crypto_pair()
        original = bridge.peer_public_keys["phone-1"]
        with mock.patch("pc.gateway_crypto.serialization.load_der_public_key",
                        wraps=__import__("pc.gateway_crypto", fromlist=["serialization"]).serialization.load_der_public_key) as load:
            one = bridge._key_for_peer("phone-1")
            self.assertEqual(bridge._key_for_peer("phone-1"), one)
            self.assertEqual(load.call_count, 1)
            bridge.peer_public_keys.pop("phone-1")
            with self.assertRaisesRegex(ValueError, "Missing X25519"):
                bridge._key_for_peer("phone-1")
            bridge.peer_public_keys["phone-1"] = original
            self.assertEqual(bridge._key_for_peer("phone-1"), one)
            self.assertEqual(load.call_count, 2)
            _, changed = generate_device_identity()
            bridge.peer_public_keys["phone-1"] = changed
            self.assertNotEqual(bridge._key_for_peer("phone-1"), one)
            self.assertEqual(load.call_count, 3)


if __name__ == "__main__":
    unittest.main()
