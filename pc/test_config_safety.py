from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pc.starly_bridge import BridgeApp, BridgeConfig, BridgeServer
from pc.gateway_crypto import GatewayCrypto, generate_device_identity


class ConfigSafetyTests(unittest.TestCase):
    def test_desktop_questions_default_on_and_manual_off_survives_reload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            with mock.patch('pc.starly_bridge.CONFIG_PATH', path), \
                 mock.patch('pc.starly_bridge.protect_secret', side_effect=lambda value: value), \
                 mock.patch('pc.starly_bridge.unprotect_secret', side_effect=lambda value: value):
                config = BridgeConfig.load()
                self.assertTrue(config.native_questions_enabled)
                stored = json.loads(path.read_text(encoding='utf-8'))
                stored.pop('native_questions_enabled')
                path.write_text(json.dumps(stored), encoding='utf-8')
                migrated = BridgeConfig.load()
                self.assertTrue(migrated.native_questions_enabled)
                migrated.set_native_questions_enabled(False)
                with mock.patch.dict('os.environ', {'STARLY_NATIVE_QUESTIONS': '1'}):
                    disabled = BridgeConfig.load()
                self.assertFalse(disabled.native_questions_enabled)
                self.assertEqual(disabled.token, config.token)
                self.assertEqual(disabled.gateway_device_id, config.gateway_device_id)
                self.assertEqual(disabled.autostart_enabled, config.autostart_enabled)
                with mock.patch('pc.starly_bridge.os.replace', side_effect=OSError('disk unavailable')):
                    with self.assertRaises(OSError):
                        disabled.set_native_questions_enabled(True)
                self.assertFalse(disabled.native_questions_enabled)
                self.assertFalse(BridgeConfig.load().native_questions_enabled)
                disabled.set_native_questions_enabled(True)
                self.assertTrue(BridgeConfig.load().native_questions_enabled)

    def test_desktop_question_switch_rolls_back_if_save_fails(self) -> None:
        app = BridgeApp.__new__(BridgeApp)
        app.root = mock.Mock()
        app.config = BridgeConfig()
        app.config.save = mock.Mock(side_effect=OSError('write failed'))
        app.native_questions_var = mock.Mock()
        app.native_questions_var.get.return_value = False
        app.server = mock.Mock()
        with mock.patch('pc.starly_bridge.messagebox.showerror') as error:
            app._toggle_native_questions()
            error.assert_called_once()
        app.native_questions_var.set.assert_called_once_with(True)
        app.server.apply_question_preference.assert_not_called()

    def test_phone_names_persist_and_failed_save_does_not_change_pairing_or_name(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            with mock.patch('pc.starly_bridge.CONFIG_PATH', path), \
                 mock.patch('pc.starly_bridge.protect_secret', side_effect=lambda value: value), \
                 mock.patch('pc.starly_bridge.unprotect_secret', side_effect=lambda value: value):
                config = BridgeConfig(token='a' * 40, gateway_token='b' * 40,
                                      gateway_pairing_id='existing-pair', gateway_device_credential='c' * 40)
                config.save()
                old = BridgeConfig.load()
                self.assertEqual(old.phone_display_names, {})
                old.set_phone_display_name('phone-existing', '自动名称', reported=True)
                old.set_phone_display_name('phone-existing', '  工作手机  ')
                stored = BridgeConfig.load()
                self.assertEqual(stored.phone_display_names, {'phone-existing': '工作手机'})
                self.assertEqual(stored.reported_phone_names, {'phone-existing': '自动名称'})
                self.assertEqual(stored.gateway_pairing_id, config.gateway_pairing_id)
                self.assertEqual(stored.gateway_device_credential, config.gateway_device_credential)
                self.assertEqual(stored.token, config.token)
                with mock.patch.object(stored, 'save', side_effect=OSError('write failed')):
                    with self.assertRaises(OSError):
                        stored.set_phone_display_name('phone-existing', '新名称')
                self.assertEqual(stored.phone_display_names, {'phone-existing': '工作手机'})
                with self.assertRaises(ValueError):
                    stored.set_phone_display_name('phone-existing', '折行\n名称')
                stored.set_phone_display_name('phone-existing', '')
                self.assertEqual(BridgeConfig.load().phone_display_names, {})
                self.assertEqual(BridgeConfig.load().reported_phone_names, {'phone-existing': '自动名称'})

    def test_diagnostic_start_preserves_existing_autostart(self) -> None:
        app = BridgeApp.__new__(BridgeApp)
        app.config = BridgeConfig(autostart_enabled=True)
        app._write_autostart = mock.Mock()
        with mock.patch.dict('os.environ', {'STARLY_PRESERVE_AUTOSTART': '1'}):
            app._apply_autostart_preference()
        app._write_autostart.assert_not_called()
        with mock.patch.dict('os.environ', {}, clear=True):
            app._apply_autostart_preference()
        app._write_autostart.assert_called_once_with(True)

    def test_pins_survive_reload_and_failed_replace_preserves_original(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            with mock.patch('pc.starly_bridge.CONFIG_PATH', path), \
                 mock.patch('pc.starly_bridge.protect_secret', side_effect=lambda value: value), \
                 mock.patch('pc.starly_bridge.unprotect_secret', side_effect=lambda value: value):
                config = BridgeConfig(token='a' * 40, gateway_token='b' * 40,
                    gateway_peer_public_keys={'phone': 'public-key'},
                    gateway_verified_peer_keys={'phone': 'public-key'},
                    gateway_peer_trust_initialized=True, revoked_phone_ids={'phone-removed'})
                config.save()
                before = path.read_bytes()
                loaded = BridgeConfig.load()
                self.assertEqual(loaded.gateway_peer_public_keys, {'phone': 'public-key'})
                self.assertEqual(loaded.gateway_verified_peer_keys, {'phone': 'public-key'})
                self.assertTrue(loaded.gateway_peer_trust_initialized)
                self.assertEqual(loaded.revoked_phone_ids, {'phone-removed'})
                loaded.gateway_last_seq = 10
                with mock.patch('pc.starly_bridge.os.replace', side_effect=OSError('blocked')):
                    with self.assertRaises(OSError):
                        loaded.save()
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(list(Path(directory).glob('*.tmp')), [])

    def test_invalid_existing_config_is_never_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            original = b'{invalid json\n'
            path.write_bytes(original)
            with mock.patch('pc.starly_bridge.CONFIG_PATH', path):
                with self.assertRaisesRegex(RuntimeError, '原文件已保留'):
                    BridgeConfig.load()
            self.assertEqual(path.read_bytes(), original)

    def test_failed_trust_save_rolls_back_memory(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.config = BridgeConfig(token='a' * 40, gateway_token='b' * 40)
        server.config.save = mock.Mock(side_effect=OSError('disk unavailable'))
        with self.assertRaises(OSError):
            server._handle_gateway_peer_key('phone', 'new-key')
        self.assertNotIn('phone', server.config.gateway_peer_public_keys)
        with self.assertRaises(OSError):
            server._handle_gateway_trust_initialized()
        self.assertFalse(server.config.gateway_peer_trust_initialized)

    def test_send_counter_reserves_before_use_and_rolls_back_failed_save(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.config = BridgeConfig(token='a' * 40, gateway_token='b' * 40,
                                     gateway_send_counter=100)
        server.config.save = mock.Mock()
        server._handle_gateway_send_counter(101)
        self.assertEqual(server.config.gateway_send_counter, 164)
        self.assertEqual(server.config.save.call_count, 1)
        server._handle_gateway_send_counter(164)
        self.assertEqual(server.config.save.call_count, 1)
        server.config.save.side_effect = OSError('disk unavailable')
        with self.assertRaises(OSError):
            server._handle_gateway_send_counter(165)
        self.assertEqual(server.config.gateway_send_counter, 164)
        server.config.save.side_effect = None
        server._handle_gateway_send_counter(165)
        self.assertEqual(server.config.gateway_send_counter, 228)

    def test_restart_skips_reserved_counters_and_failed_save_sends_nothing(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.config = BridgeConfig(token='a' * 40, gateway_token='b' * 40)
        server.config.save = mock.Mock()
        pc_private, pc_public = generate_device_identity()
        phone_private, phone_public = generate_device_identity()
        sender = GatewayCrypto('b' * 40, 'pair', 'pc', private_key=pc_private,
            peer_public_keys={'phone': phone_public}, send_counter_handler=server._handle_gateway_send_counter)
        receiver = GatewayCrypto('b' * 40, 'pair', 'phone', private_key=phone_private,
            peer_public_keys={'pc': pc_public})
        first = sender.encrypt({'n': 1}, 'phone')
        self.assertEqual(first['counter'], 1)
        self.assertEqual(server.config.gateway_send_counter, 64)
        self.assertEqual(receiver.decrypt(first)['n'], 1)
        restarted = GatewayCrypto('b' * 40, 'pair', 'pc', send_counter=server.config.gateway_send_counter,
            private_key=pc_private, peer_public_keys={'phone': phone_public},
            send_counter_handler=server._handle_gateway_send_counter)
        server.config.save.side_effect = OSError('disk unavailable')
        with self.assertRaises(OSError):
            restarted.encrypt({'n': 2}, 'phone')
        self.assertEqual(server.config.gateway_send_counter, 64)
        server.config.save.side_effect = None
        next_frame = restarted.encrypt({'n': 3}, 'phone')
        self.assertEqual(next_frame['counter'], 66)
        self.assertEqual(receiver.decrypt(next_frame)['n'], 3)


if __name__ == '__main__':
    unittest.main()
