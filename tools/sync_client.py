#!/usr/bin/env python3
"""Reference "fake iPad" client for the Lecture Sum sync server (stdlib only)."""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import secrets
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _sync_http as H  # noqa: E402

P = "/sync/v1"


def hexid() -> str:
    return secrets.token_hex(6)


def req(st, method, path, ok=(200, 201), **kw):
    status, hdrs, data = H.call(st, method, P + path, **kw)
    H.check(status, data, ok)
    return hdrs, data


def jreq(st, method, path, ok=(200, 201), **kw):
    return json.loads(req(st, method, path, ok, **kw)[1])


def pair(sp: Path, payload: str, name: str = "Fake iPad") -> dict:
    if payload.startswith("@"):
        payload = Path(payload[1:]).read_text()
    p = json.loads(payload)
    st = {"hosts": p["hosts"], "host": None, "port": p["port"], "fp": p["fp"], "token": "",
          "device_id": H.load_state(sp).get("device_id") or hexid(), "cursor": 0}
    last = None
    for h in p["hosts"]:  # first reachable host whose cert matches the pin
        try:
            H.probe(h, p["port"], p["fp"])
            st["host"] = h
            break
        except H.FpMismatch:
            raise
        except OSError as e:
            last = e
    if not st["host"]:
        raise ConnectionError(f"no host reachable ({last})")
    out = jreq(st, "POST", "/pair", auth=False,
               json_body={"code": p["code"], "device_name": name, "device_id": st["device_id"]})
    st["token"], st["device_id"] = out["token"], out["device_id"]
    H.save_state(sp, st)
    return {"device_id": st["device_id"], "host": st["host"]}


def hello(st) -> dict:
    return H.probe(st["host"] or H.hosts_in_order(st)[0], int(st["port"]), st["fp"])


def changes(st, since=0, wait=0.0, limit=500) -> dict:
    return jreq(st, "GET", f"/changes?since={since}&limit={limit}&wait={wait}", read_timeout=wait + 30)


def changes_all(st, since=None) -> tuple:
    """Fetch every page. On epoch change or server `reset` the local mirror is stale: restart from 0
    (the returned items then replace the whole local copy)."""
    cur = st.get("cursor", 0) if since is None else since
    items = []
    while True:
        d = changes(st, cur)
        ep = d.get("epoch")
        if d.get("reset") or (ep and st.get("epoch") and ep != st["epoch"]):
            st["epoch"] = ep or st.get("epoch")
            cur, items = 0, []
            continue
        st["epoch"] = ep or st.get("epoch")
        items += d["items"]
        cur = d.get("cursor", cur)
        if not d.get("more"):
            return items, cur


def mkcourse(st, name: str) -> dict:
    return jreq(st, "POST", "/courses", json_body={"id": hexid(), "name": name})


def put_all(st, path, upload_id, chunk=None, log=None, stop_after=None) -> int:
    """Resume via GET offset, then PUT the rest (the whole remainder in one request unless `chunk`).
    `stop_after` (requests) is a test hook to simulate an interrupted run. Returns the final offset."""
    path = Path(path)
    size = path.stat().st_size
    off = jreq(st, "GET", f"/uploads/{upload_id}")["offset"]
    sent = 0
    while off < size:
        if stop_after is not None and sent >= stop_after:
            return off
        with open(path, "rb") as f:
            f.seek(off)
            data = f.read(size - off if not chunk else min(chunk, size - off))
        for attempt in range(3):
            try:
                status, _, body = H.call(st, "PUT", f"{P}/uploads/{upload_id}?offset={off}", body=data,
                                         headers={"Content-Type": "application/octet-stream"})
                break
            except ConnectionError:
                if attempt == 2:
                    raise
                off = jreq(st, "GET", f"/uploads/{upload_id}")["offset"]
                data = None
                break
        if data is None:
            continue
        if status == 409:
            off = json.loads(body)["offset"]
            continue
        H.check(status, body)
        off = json.loads(body)["offset"]
        sent += 1
        if log:
            log(f"uploaded {off}/{size}")
    return off


def upload_audio(st, path, course, title=None, typ="lecture", lang="auto", chunk=None,
                 upload_id=None, job_id=None, pins=None, log=None, stop_after=None) -> dict:
    path = Path(path)
    upload_id = upload_id or hexid()
    off = put_all(st, path, upload_id, chunk, log, stop_after)
    if off < path.stat().st_size:
        return {"upload_id": upload_id, "offset": off}
    ext = path.suffix.lstrip(".").lower() or "m4a"
    fin = {"kind": "job", "id": job_id or hexid(), "course_id": course, "title": title or path.stem,
           "type": typ, "lang": lang, "ext": ext, "pins": pins or [],
           "recorded_at": datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat()}
    return jreq(st, "POST", f"/uploads/{upload_id}/finish", json_body=fin)


def watch(st, job_id, timeout=900, log=print) -> dict:
    end, cur = time.monotonic() + timeout, st.get("cursor", 0)
    last = None
    while time.monotonic() < end:
        d = changes(st, cur, wait=25)
        cur = d.get("cursor", cur)
        for it in d["items"]:
            j = it.get("data") or {}
            if it.get("entity") == "job" and it.get("id") == job_id and j:
                line = f"{j.get('status')} {j.get('progress', '')} {j.get('stage', '')}".strip()
                if line != last:
                    log(line)
                    last = line
                if j.get("status") in ("done", "error"):
                    return j
    raise TimeoutError(f"job {job_id} not finished in {timeout}s")


def pdf_upload(st, path, course, doc_id=None, resumable=False, upload_id=None, chunk=None) -> dict:
    path = Path(path)
    if resumable:
        upload_id = upload_id or hexid()
        put_all(st, path, upload_id, chunk)
        return jreq(st, "POST", f"/uploads/{upload_id}/finish",
                    json_body={"kind": "document", "id": doc_id or hexid(), "course_id": course,
                               "title": path.stem})
    b = uuid.uuid4().hex
    mime = mimetypes.guess_type(path.name)[0] or "application/pdf"
    body = (f'--{b}\r\nContent-Disposition: form-data; name="id"\r\n\r\n{doc_id or hexid()}\r\n'
            f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
            f"Content-Type: {mime}\r\n\r\n").encode() + path.read_bytes() + f"\r\n--{b}--\r\n".encode()
    return jreq(st, "POST", f"/courses/{course}/documents", body=body,
                headers={"Content-Type": f"multipart/form-data; boundary={b}"})


def download(st, path, out_path) -> None:
    with open(out_path, "wb") as f:
        status, _, data = H.call(st, "GET", P + path, out=f)
    H.check(status, data)


def ink_put(st, doc, page, path, updated_at=None) -> dict:
    ts = updated_at or datetime.now().astimezone().isoformat()
    return jreq(st, "PUT", f"/documents/{doc}/ink/{page}", body=Path(path).read_bytes(),
                headers={"X-Updated-At": ts, "Content-Type": "application/octet-stream"})


def ink_get(st, doc, page, out_path) -> str:
    with open(out_path, "wb") as f:
        status, hdrs, data = H.call(st, "GET", f"{P}/documents/{doc}/ink/{page}", out=f)
    H.check(status, data)
    return next((v for k, v in hdrs.items() if k.lower() == "x-updated-at"), "")


def build_parser():
    ap = argparse.ArgumentParser(prog="sync_client", description="Fake iPad client for Lecture Sum sync")
    ap.add_argument("--state", help="state file (default ~/.lecture-sum-sync-client.json or $LS_SYNC_STATE)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def cmd(name, help_, *args, **opts):
        s = sub.add_parser(name, help=help_, description=help_)
        for a, kw in args:
            s.add_argument(a, **kw)
        return s
    cmd("pair", "pair using the QR payload JSON (or @file)", ("payload", {}), ("--name", {"default": "Fake iPad"}))
    cmd("hello", "check server and pinned fingerprint")
    cmd("changes", "print change items as JSON lines", ("--since", {"type": int}),
        ("--wait", {"type": float, "default": 0}), ("--all", {"action": "store_true"}))
    cmd("courses", "list courses")
    cmd("mkcourse", "create a course", ("name", {}))
    cmd("upload-audio", "resumable audio upload then create job", ("file", {}), ("--course", {"required": True}),
        ("--title", {}), ("--type", {"default": "lecture"}), ("--lang", {"default": "auto"}),
        ("--chunk-mb", {"type": float, "default": 0}), ("--upload-id", {}))
    cmd("watch", "long-poll until the job is done/error", ("job_id", {}), ("--timeout", {"type": float, "default": 900}))
    cmd("pdf-upload", "upload a PDF to a course", ("file", {}), ("--course", {"required": True}),
        ("--resumable", {"action": "store_true"}), ("--upload-id", {}))
    cmd("pdf", "download a document's PDF", ("doc_id", {}), ("out", {}))
    cmd("pack", "request a study pack", ("doc_id", {}))
    cmd("ink-put", "upload ink for a page", ("doc_id", {}), ("page", {"type": int}), ("file", {}),
        ("--updated-at", {}))
    cmd("ink-get", "download ink for a page", ("doc_id", {}), ("page", {"type": int}), ("out", {}))
    cmd("ink-list", "list ink pages", ("doc_id", {}))
    return ap


def dump(o):
    print(json.dumps(o, ensure_ascii=False))


def run(a) -> int:
    sp = H.state_path(a.state)
    if a.cmd == "pair":
        dump(pair(sp, a.payload, a.name))
        return 0
    st = H.load_state(sp)
    if not st.get("token"):
        print("not paired: run `pair` first", file=sys.stderr)
        return 2
    c = a.cmd
    if c == "hello":
        dump(hello(st))
    elif c == "changes":
        if a.all:
            items, cur = changes_all(st, a.since)
            st["cursor"] = cur
            for it in items:
                dump(it)
        else:
            d = changes(st, a.since if a.since is not None else st.get("cursor", 0), a.wait)
            st["epoch"] = d.get("epoch") or st.get("epoch")
            if d.get("reset"):
                st["cursor"] = 0  # stale mirror: next `changes --all` refetches everything
            for it in d["items"]:
                dump(it)
    elif c == "courses":
        dump(jreq(st, "GET", "/courses"))
    elif c == "mkcourse":
        dump(mkcourse(st, a.name))
    elif c == "upload-audio":
        dump(upload_audio(st, a.file, a.course, a.title, a.type, a.lang, int(a.chunk_mb * (1 << 20)) or None,
                          a.upload_id, log=lambda m: print(m, file=sys.stderr)))
    elif c == "watch":
        dump(watch(st, a.job_id, a.timeout, log=lambda m: print(m, file=sys.stderr)))
    elif c == "pdf-upload":
        dump(pdf_upload(st, a.file, a.course, resumable=a.resumable, upload_id=a.upload_id))
    elif c == "pdf":
        download(st, f"/documents/{a.doc_id}/file", a.out)
    elif c == "pack":
        dump(jreq(st, "POST", f"/documents/{a.doc_id}/pack"))
    elif c == "ink-put":
        dump(ink_put(st, a.doc_id, a.page, a.file, a.updated_at))
    elif c == "ink-get":
        print(ink_get(st, a.doc_id, a.page, a.out))
    elif c == "ink-list":
        dump(jreq(st, "GET", f"/documents/{a.doc_id}/ink"))
    H.save_state(sp, st)  # remembers working host and cursor
    return 0


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    try:
        return run(a)
    except H.HttpError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except (H.FpMismatch, ConnectionError, TimeoutError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
