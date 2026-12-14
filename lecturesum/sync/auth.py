"""Pairing codes and device tokens. Only SHA-256 hashes are stored."""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
from datetime import datetime

CODE_TTL = 600
MAX_FAILS = 5
FAIL_WINDOW = 600
_ID_RE = re.compile(r"[0-9a-f]{12}")
SEEN_THROTTLE = 60


class PairError(Exception):
    """args[0] is one of 'expired', 'invalid', 'locked'."""


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def _clean_name(name: str | None) -> str:
    return " ".join((name or "").split())[:60].strip() or "iPad"


class Auth:
    def __init__(self, db, clock=time.time):
        self.db, self.clock = db, clock
        self._fails: list[float] = []
        self._locked = False
        self._seen: dict[str, float] = {}

    def new_pair_code(self) -> tuple[str, float]:
        code = base64.b32encode(secrets.token_bytes(16)).decode().rstrip("=")
        exp = self.clock() + CODE_TTL
        with self.db.lock:
            self.db.conn.execute("UPDATE pair_codes SET used=1 WHERE used=0")
            self.db.conn.execute("INSERT INTO pair_codes(code_hash, expires_at, used) VALUES (?,?,0)",
                                 (_h(code), exp))
            self.db.conn.commit()
            self._fails = []
            self._locked = False
        return code, exp

    def pair(self, code, device_name, device_id) -> tuple[str, str]:
        if not isinstance(code, str) or not isinstance(device_name, (str, type(None))) \
                or not isinstance(device_id, (str, type(None))):
            raise PairError("invalid")
        now = self.clock()
        ch = _h((code or "").strip().upper())
        token = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        did = device_id if device_id and _ID_RE.fullmatch(device_id) else secrets.token_hex(6)
        with self.db.lock:
            try:
                self._fails = [t for t in self._fails if now - t < FAIL_WINDOW]
                if self._locked or len(self._fails) >= MAX_FAILS:
                    self._locked = True
                    raise PairError("locked")
                cur = self.db.conn.execute(
                    "UPDATE pair_codes SET used=1 WHERE code_hash=? AND used=0 AND expires_at>=?", (ch, now))
                if cur.rowcount != 1:
                    row = self.db.conn.execute("SELECT expires_at, used FROM pair_codes WHERE code_hash=?",
                                               (ch,)).fetchone()
                    self._fails.append(now)
                    self.db.conn.commit()
                    raise PairError("expired" if row and not row["used"] else "invalid")
                self.db.conn.execute(
                    "INSERT INTO devices(id, name, token_hash, created_at, last_seen, revoked) VALUES (?,?,?,?,?,0) "
                    "ON CONFLICT(id) DO UPDATE SET name=excluded.name, token_hash=excluded.token_hash, "
                    "last_seen=excluded.last_seen, revoked=0",
                    (did, _clean_name(device_name), _h(token), _now_iso(), _now_iso()))
                self.db.conn.commit()
            except BaseException:
                self.db.conn.rollback()
                raise
        return did, token

    def verify(self, token: str) -> str | None:
        if not token:
            return None
        th = _h(token)
        with self.db.lock:
            for r in self.db.conn.execute("SELECT id, token_hash FROM devices WHERE token_hash=? AND revoked=0", (th,)):
                if hmac.compare_digest(r["token_hash"], th):
                    t = self.clock()
                    if t - self._seen.get(r["id"], -1e18) >= SEEN_THROTTLE:
                        self._seen[r["id"]] = t
                        self.db.conn.execute("UPDATE devices SET last_seen=? WHERE id=?", (_now_iso(), r["id"]))
                        self.db.conn.commit()
                    return r["id"]
        return None

    def devices(self) -> list[dict]:
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT id, name, created_at, last_seen, revoked FROM devices ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    def revoke(self, device_id: str) -> None:
        with self.db.lock:
            self.db.conn.execute("UPDATE devices SET revoked=1 WHERE id=?", (device_id,))
            self.db.conn.commit()
