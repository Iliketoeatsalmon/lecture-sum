"""Self-signed EC P-256 TLS certificate for the sync server (created once)."""
from __future__ import annotations

import datetime
import logging
import os
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from .. import paths

log = logging.getLogger(__name__)


def _fingerprint(cert: x509.Certificate) -> str:
    return cert.fingerprint(hashes.SHA256()).hex()


def _generate(cert_p: Path, key_p: Path) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "LectureSum Sync")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .sign(key, hashes.SHA256()))
    ktmp, ctmp = key_p.with_suffix(".pem.tmp"), cert_p.with_suffix(".pem.tmp")
    for t in (ktmp, ctmp):
        t.unlink(missing_ok=True)
    fd = os.open(ktmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    ctmp.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    os.replace(ktmp, key_p)
    os.replace(ctmp, cert_p)


def _load(cert_p: Path, key_p: Path) -> x509.Certificate:
    cert = x509.load_pem_x509_certificate(cert_p.read_bytes())
    key = serialization.load_pem_private_key(key_p.read_bytes(), password=None)
    pub = serialization.PublicFormat.SubjectPublicKeyInfo
    enc = serialization.Encoding.DER
    if cert.public_key().public_bytes(enc, pub) != key.public_key().public_bytes(enc, pub):
        raise ValueError("cert/key mismatch")
    os.chmod(key_p, 0o600)
    return cert


def ensure_cert(home: Path | None = None) -> tuple[Path, Path, str]:
    d = (home or paths.home()) / "sync"
    d.mkdir(parents=True, exist_ok=True)
    cert_p, key_p = d / "cert.pem", d / "key.pem"
    try:
        cert = _load(cert_p, key_p)
    except Exception as e:
        if cert_p.exists() or key_p.exists():
            log.warning("sync TLS cert unusable (%s); regenerating, paired iPads must re-pair", e)
        _generate(cert_p, key_p)
        cert = _load(cert_p, key_p)
    return cert_p, key_p, _fingerprint(cert)
