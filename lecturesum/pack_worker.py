"""Study-pack job processing for the worker."""
from __future__ import annotations

import datetime as dt
import logging

from . import config, core, events, health, studypack, studypack_export
from .catalog import Document

log = logging.getLogger(__name__)


def process_pack(worker, doc: Document) -> None:
    cat = worker.catalog

    def upd(**f):
        d = cat.update_document(doc.id, **f)
        events.bump()
        return d

    try:
        cfg = config.load()
        upd(pack_status="working", pack_error=None)
        course = cat.course(doc.course_id)
        cname = course.name if course else ""
        if doc.pages <= 0 or doc.pages > studypack.MAX_PAGES:
            msg = "ไฟล์ยาวเกินไป — แยกเป็นบทก่อน" if doc.pages > 0 else "PDF ไม่มีหน้า"
            upd(pack_status="error", pack_error=msg)
            return
        run = worker._run_pack or studypack.run
        try:
            md = run(pdf_path=doc.path, pages=doc.pages, title=doc.title, course=cname, model=cfg["claude_model"])
        except core.SummaryError as e:
            if not isinstance(e, studypack.PackInputError):
                health.invalidate_claude()
            upd(pack_status="error", pack_error=str(e))
            return
        cur = upd(pack_md=md, pack_model=cfg["claude_model"],
                  pack_updated_at=dt.datetime.now().isoformat(timespec="seconds"),
                  pack_status="done", pack_error=None)
        if cfg.get("vault_path"):
            export = worker._export_pack or studypack_export.export
            try:
                path = export(cur, cname, md, vault=cfg["vault_path"], folders=cfg["folders"],
                              date=dt.date.today().isoformat())
                upd(note_path=path)
            except Exception as e:
                log.exception("pack export failed for %s", doc.id)
                upd(pack_error=str(e) or e.__class__.__name__)
    except Exception as e:
        log.exception("pack %s failed", doc.id)
        try:
            upd(pack_status="error", pack_error=str(e) or e.__class__.__name__)
        except Exception:
            log.exception("could not record pack error for %s", doc.id)
