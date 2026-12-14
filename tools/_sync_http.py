"""HTTP/TLS helpers for the reference sync client: fingerprint pinning, host failover, state file."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import socket
import ssl
import tempfile
from pathlib import Path


class FpMismatch(Exception):
    pass


class HttpError(Exception):
    def __init__(self, status: int, detail, body=None):
        super().__init__(f"HTTP {status}: {detail}")
        self.status, self.detail, self.body = status, detail, body


def state_path(override: str | None = None) -> Path:
    return Path(override or os.environ.get("LS_SYNC_STATE") or Path.home() / ".lecture-sum-sync-client.json")


def load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save_state(path: Path, st: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".sync-state-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(st, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def connect(host: str, port: int, fp: str, timeout: float = 3.0, read_timeout: float = 60.0):
    """TLS connect and verify the pinned fingerprint BEFORE anything else is sent."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
    try:
        conn.connect()
        got = hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()
        if got != fp.lower():
            raise FpMismatch(f"fingerprint mismatch on {host}: server {got[:16]}.. != pinned {fp[:16]}..")
        conn.sock.settimeout(read_timeout)
    except BaseException:
        conn.close()
        raise
    return conn


def hosts_in_order(st: dict) -> list[str]:
    hs = list(st.get("hosts") or [])
    if st.get("host") in hs:
        hs.remove(st["host"])
        hs.insert(0, st["host"])
    return hs


def call(st: dict, method: str, path: str, *, body: bytes | None = None, headers: dict | None = None,
         json_body=None, auth: bool = True, out=None, read_timeout: float = 60.0):
    """One request with host failover. Returns (status, headers, data). With `out` (file object) the
    body is streamed there and data is b''. Raises FpMismatch / HttpError(only via check())."""
    hdrs = dict(headers or {})
    if json_body is not None:
        body = json.dumps(json_body).encode()
        hdrs["Content-Type"] = "application/json"
    if auth:
        hdrs["Authorization"] = "Bearer " + st["token"]
    last: Exception | None = None
    for h in hosts_in_order(st):
        try:
            conn = connect(h, int(st["port"]), st["fp"], read_timeout=read_timeout)
        except FpMismatch:
            raise
        except OSError as e:
            last = e
            continue
        try:
            conn.request(method, path, body=body, headers=hdrs)
            r = conn.getresponse()
            if out is not None and r.status < 300:
                while chunk := r.read(1 << 20):
                    out.write(chunk)
                data = b""
            else:
                data = r.read()
            st["host"] = h
            return r.status, dict(r.getheaders()), data
        except (OSError, http.client.HTTPException) as e:
            last = e
        finally:
            conn.close()
    raise ConnectionError(f"no host reachable ({last})")


def check(status: int, data: bytes, ok=(200, 201)):
    if status in ok:
        return
    try:
        body = json.loads(data)
        detail = body.get("detail", body) if isinstance(body, dict) else body
    except ValueError:
        body, detail = None, data[:200].decode("utf-8", "replace")
    raise HttpError(status, detail, body)


def probe(host: str, port: int, fp: str) -> dict:
    """GET /hello with pinning; also require hello.fp == pin."""
    conn = connect(host, port, fp)
    try:
        conn.request("GET", "/sync/v1/hello")
        r = conn.getresponse()
        data = r.read()
    finally:
        conn.close()
    check(r.status, data)
    hello = json.loads(data)
    if str(hello.get("fp", "")).lower() != fp.lower():
        raise FpMismatch("hello fingerprint differs from pinned fingerprint")
    return hello
