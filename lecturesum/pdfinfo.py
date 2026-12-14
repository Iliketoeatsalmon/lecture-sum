"""Validate a PDF and count its pages."""
from __future__ import annotations

from pypdf import PdfReader


class PdfError(Exception):
    pass


def inspect(path) -> dict:
    try:
        with open(path, "rb") as f:
            if b"%PDF" not in f.read(1024):
                raise PdfError("ไม่ใช่ไฟล์ PDF")
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfError("PDF ถูกล็อกรหัสผ่าน")
        return {"pages": len(reader.pages)}
    except PdfError:
        raise
    except Exception as e:
        if "encrypt" in str(e).lower() or "password" in str(e).lower():
            raise PdfError("PDF ถูกล็อกรหัสผ่าน") from None
        raise PdfError("อ่านไฟล์ PDF ไม่ได้") from None
