import stat

import pytest

from lecturesum.catalog import Catalog
from lecturesum.db import DB
from lecturesum.sync import schema
from lecturesum.sync.auth import Auth, PairError
from lecturesum.sync.certs import ensure_cert


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _auth(tmp_path):
    db = DB(tmp_path / "t.db")
    Catalog(db)
    schema.install(db)
    clk = Clock()
    return Auth(db, clk), db, clk


def test_cert_created_once_stable(tmp_path):
    c1, k1, f1 = ensure_cert(tmp_path)
    mtime = c1.stat().st_mtime_ns
    c2, k2, f2 = ensure_cert(tmp_path)
    assert (c1, k1, f1) == (c2, k2, f2) and c2.stat().st_mtime_ns == mtime
    assert c1 == tmp_path / "sync" / "cert.pem"
    assert stat.S_IMODE(k1.stat().st_mode) == 0o600
    assert len(f1) == 64 and f1 == f1.lower()


def test_pair_success_and_verify(tmp_path):
    a, db, _ = _auth(tmp_path)
    code, exp = a.new_pair_code()
    assert exp == 1600.0 and len(code) == 26
    did, tok = a.pair(code, "  My   iPad ", None)
    assert len(did) == 12 and a.verify(tok) == did
    assert a.verify("nope") is None
    d = a.devices()[0]
    assert d["name"] == "My iPad" and d["last_seen"]
    assert tok not in str(db.conn.execute("SELECT * FROM devices").fetchall()[0][:])
    assert code not in str([tuple(r) for r in db.conn.execute("SELECT * FROM pair_codes")])


def test_client_device_id_and_default_name(tmp_path):
    a, _, _ = _auth(tmp_path)
    did, _ = a.pair(a.new_pair_code()[0], "", "abcdef012345")
    assert did == "abcdef012345" and a.devices()[0]["name"] == "iPad"
    did2, _ = a.pair(a.new_pair_code()[0], "x" * 100, "BAD")
    assert did2 != "BAD" and len(did2) == 12


def test_single_use(tmp_path):
    a, _, _ = _auth(tmp_path)
    code, _ = a.new_pair_code()
    a.pair(code, "a", None)
    with pytest.raises(PairError) as e:
        a.pair(code, "b", None)
    assert e.value.args[0] == "invalid"


def test_expired(tmp_path):
    a, _, clk = _auth(tmp_path)
    code, _ = a.new_pair_code()
    clk.t += 601
    with pytest.raises(PairError) as e:
        a.pair(code, "a", None)
    assert e.value.args[0] == "expired"


def test_new_code_invalidates_old(tmp_path):
    a, _, _ = _auth(tmp_path)
    old, _ = a.new_pair_code()
    a.new_pair_code()
    with pytest.raises(PairError):
        a.pair(old, "a", None)


def test_lockout_and_unlock(tmp_path):
    a, _, clk = _auth(tmp_path)
    code, _ = a.new_pair_code()
    for _ in range(5):
        with pytest.raises(PairError) as e:
            a.pair("WRONG", "a", None)
        assert e.value.args[0] == "invalid"
    with pytest.raises(PairError) as e:
        a.pair(code, "a", None)
    assert e.value.args[0] == "locked"
    clk.t += 3000
    with pytest.raises(PairError) as e:
        a.pair(code, "a", None)
    assert e.value.args[0] == "locked"
    code2, _ = a.new_pair_code()
    assert a.pair(code2, "a", None)


def test_revoke(tmp_path):
    a, _, _ = _auth(tmp_path)
    did, tok = a.pair(a.new_pair_code()[0], "a", None)
    a.revoke(did)
    assert a.verify(tok) is None and a.devices()[0]["revoked"]


def test_device_id_newline_rejected(tmp_path):
    a, _, _ = _auth(tmp_path)
    did, _ = a.pair(a.new_pair_code()[0], "a", "abcdef012345\n")
    assert did != "abcdef012345\n" and len(did) == 12


def test_cert_garbage_regenerated(tmp_path):
    c, k, f1 = ensure_cert(tmp_path)
    c.write_text("garbage")
    _, _, f2 = ensure_cert(tmp_path)
    assert f2 != f1 and ensure_cert(tmp_path)[2] == f2


def test_cert_mismatch_regenerated_and_mode(tmp_path):
    c, k, f1 = ensure_cert(tmp_path)
    other = tmp_path / "o"
    c2, k2, _ = ensure_cert(other)
    k.write_bytes(k2.read_bytes())
    k.chmod(0o644)
    _, _, f2 = ensure_cert(tmp_path)
    assert f2 != f1 and stat.S_IMODE(k.stat().st_mode) == 0o600
    k.chmod(0o644)
    ensure_cert(tmp_path)
    assert stat.S_IMODE(k.stat().st_mode) == 0o600
