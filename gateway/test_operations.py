import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import websockets

from gateway.backup import backup_gateway
from gateway.starly_gateway import GatewayStore, StarlyGateway


class BackupTests(unittest.TestCase):
    def test_consistent_backup_includes_wal_and_restricts_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            database = base / "gateway.sqlite3"
            connection = sqlite3.connect(database)
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("CREATE TABLE sample (value TEXT)")
            connection.execute("INSERT INTO sample VALUES ('committed')")
            connection.commit()
            pairings = base / "pairings.json"
            pairings.write_text('{"example":"hash"}', encoding="utf-8")
            try:
                archive = backup_gateway(database, pairings, base / "backups")
                if os.name != "nt":
                    self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
                with ZipFile(archive) as zf:
                    self.assertEqual(set(zf.namelist()), {"gateway.sqlite3", "pairings.json"})
                    self.assertEqual(json.loads(zf.read("pairings.json")), {"example": "hash"})
                    restored = base / "snapshot.sqlite3"
                    restored.write_bytes(zf.read("gateway.sqlite3"))
                check = sqlite3.connect(restored)
                try:
                    self.assertEqual(check.execute("SELECT value FROM sample").fetchone(), ("committed",))
                finally:
                    check.close()
            finally:
                connection.close()

    def test_missing_input_does_not_create_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            with self.assertRaises(FileNotFoundError):
                backup_gateway(base / "missing.sqlite3", base / "missing.json", base / "backups")
            self.assertFalse((base / "backups").exists())


class HealthTests(unittest.IsolatedAsyncioTestCase):
    def test_nginx_health_uses_http11_like_the_websocket_listener(self):
        installer = Path(__file__).with_name("install.sh").read_text(encoding="utf-8")
        health = installer.split("location = /health {", 1)[1].split("}", 1)[0]
        self.assertIn("proxy_http_version 1.1;", health)
        self.assertIn("proxy_pass http://127.0.0.1:8780/health;", health)

    async def test_health_checks_live_database_and_not_just_proxy(self):
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            gateway = StarlyGateway({}, store)
            server = await websockets.serve(gateway.handle, "127.0.0.1", 0,
                                            process_request=gateway.health_request)
            port = server.sockets[0].getsockname()[1]

            async def request():
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.write(b"GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
                await writer.drain()
                response = await reader.read()
                writer.close()
                await writer.wait_closed()
                return response

            try:
                self.assertIn(b"200 OK", await request())
                store.close()
                self.assertIn(b"503 Service Unavailable", await request())
            finally:
                server.close()
                await server.wait_closed()


if __name__ == "__main__":
    unittest.main()
