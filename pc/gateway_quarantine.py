"""Bounded, ciphertext-only evidence for rejected Gateway deliveries."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any


class GatewayQuarantine:
    MAX_RECORDS = 128
    MAX_PAYLOAD_BYTES = 32 * 1024 * 1024

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or Path(os.environ.get('APPDATA', Path.home())) / \
            'StarlyBridge' / 'gateway_quarantine.sqlite3'

    def record(self, pairing_id: str, receiver: str, seq: int, source: str,
               envelope: dict[str, Any], reason: str) -> None:
        # Never store decrypted text, credentials, or arbitrary extra fields
        # supplied by an unauthenticated envelope.
        allowed = ('type', 'version', 'senderDeviceId', 'counter', 'timestamp',
                   'nonce', 'ciphertext', 'tag')
        payload = json.dumps({key: envelope[key] for key in allowed if key in envelope},
                             ensure_ascii=False, separators=(',', ':'))
        digest = hashlib.sha256(payload.encode('utf-8')).hexdigest()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS rejected_messages (
                id INTEGER PRIMARY KEY, pairing_id TEXT NOT NULL,
                receiver TEXT NOT NULL, seq INTEGER NOT NULL, source TEXT NOT NULL,
                reason TEXT NOT NULL, digest TEXT NOT NULL, rejected_at INTEGER NOT NULL,
                payload TEXT NOT NULL,
                UNIQUE(pairing_id, receiver, seq, digest))''')
            db.execute('''INSERT OR IGNORE INTO rejected_messages
                (pairing_id,receiver,seq,source,reason,digest,rejected_at,payload)
                VALUES(?,?,?,?,?,?,?,?)''',
                (pairing_id, receiver, seq, source, reason, digest, int(time.time()), payload))
            rows = db.execute('SELECT id,length(CAST(payload AS BLOB)) FROM rejected_messages '
                              'ORDER BY id DESC').fetchall()
            size = 0
            discard = []
            for index, (row_id, row_size) in enumerate(rows):
                size += row_size
                if index >= self.MAX_RECORDS or size > self.MAX_PAYLOAD_BYTES:
                    discard.append((row_id,))
            db.executemany('DELETE FROM rejected_messages WHERE id=?', discard)
