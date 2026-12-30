from __future__ import annotations

import importlib
import os
import sqlite3
from contextlib import closing
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock


class TurnInstallConfigurationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # The installer runs on Linux; its pure configuration builders can be
        # checked on a Windows development host without touching the server.
        missing = {}
        if os.name == 'nt':
            missing = {'grp': types.ModuleType('grp'), 'pwd': types.ModuleType('pwd')}
        with mock.patch.dict(sys.modules, missing):
            cls.installer = importlib.import_module('gateway.install_turn')

    def test_turn_requires_auth_and_denies_sensitive_networks(self) -> None:
        config = self.installer.turn_config('203.0.113.7', '10.0.4.13', 'synthetic-secret')
        for value in ('use-auth-secret', 'static-auth-secret=synthetic-secret', 'fingerprint',
                      'no-cli', 'no-loopback-peers', 'no-multicast-peers', 'no-tcp-relay',
                      'user-quota=4', 'total-quota=32', 'external-ip=203.0.113.7/10.0.4.13',
                      'denied-peer-ip=169.254.0.0-169.254.255.255',
                      'denied-peer-ip=203.0.113.7-203.0.113.7',
                      'tls-listening-port=5349', 'min-port=49160', 'max-port=49200'):
            self.assertIn(value, config)
        self.assertNotIn('no-auth', config)

    def test_renewal_hook_is_limited_to_the_configured_lineage(self) -> None:
        hook = self.installer.deploy_hook(Path('/etc/letsencrypt/live/starly-ip'))
        self.assertIn('RENEWED_LINEAGE', hook)
        self.assertIn(str(Path('/etc/letsencrypt/live/starly-ip')), hook)
        self.assertIn('systemctl try-restart starly-turn.service', hook)
        self.assertNotIn('starly-gateway.service', hook)

    def test_required_backup_includes_valid_database_and_pairings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            data = base / 'data'
            data.mkdir()
            with closing(sqlite3.connect(data / 'gateway.sqlite3')) as database, database:
                database.execute('CREATE TABLE example (value TEXT)')
                database.execute("INSERT INTO example VALUES ('synthetic')")
            pairings = data / 'pairings.json'
            pairings.write_text('{"synthetic": true}', encoding='utf-8')
            destination = base / 'backup'
            destination.mkdir()
            # POSIX mode bits are unavailable on Windows, so the local test
            # simulates a private archive while Linux verifies real mode bits.
            mode = mock.patch.object(self.installer.stat, 'S_IMODE', return_value=0o600) if os.name == 'nt' else mock.patch.object(self.installer.stat, 'S_IMODE', wraps=self.installer.stat.S_IMODE)
            with mode:
                archive = self.installer.create_verified_backup(destination, data, pairings)
            with zipfile.ZipFile(archive) as saved:
                self.assertEqual(set(saved.namelist()), {'gateway.sqlite3', 'pairings.json'})
                self.assertEqual(saved.read('pairings.json'), b'{"synthetic": true}')
                self.assertIsNone(saved.testzip())

    def test_missing_backup_helper_stops_before_running_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            with mock.patch.object(self.installer, 'LOCAL_BACKUP', base / 'missing.py'), \
                    mock.patch.object(self.installer, 'command') as command:
                with self.assertRaisesRegex(ValueError, 'backup.py'):
                    self.installer.create_verified_backup(base, base, base / 'pairings.json')
                command.assert_not_called()

    def test_service_data_paths_follow_actual_running_process(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory) / 'actual-data'
            data.mkdir()
            (data / 'gateway.sqlite3').touch()
            pairings = data / 'actual-pairings.json'
            pairings.touch()
            environment = (f'OTHER=ignored\0STARLY_GATEWAY_DATA={data}\0'
                           f'STARLY_GATEWAY_PAIRINGS={pairings}\0').encode()
            with mock.patch.object(self.installer, 'command', return_value='123'), \
                    mock.patch.object(Path, 'read_bytes', return_value=environment):
                self.assertEqual(self.installer.gateway_data_paths(), (data.resolve(), pairings.resolve()))

    def test_service_without_explicit_data_paths_is_rejected(self) -> None:
        with mock.patch.object(self.installer, 'command', return_value='123'), \
                mock.patch.object(Path, 'read_bytes', return_value=b'OTHER=ignored\0'):
            with self.assertRaisesRegex(ValueError, 'absolute paths'):
                self.installer.gateway_data_paths()


if __name__ == '__main__':
    unittest.main()
