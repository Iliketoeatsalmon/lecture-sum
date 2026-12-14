"""Course routes + helper to resolve course_id / legacy course name for jobs."""
from __future__ import annotations

import re
from dataclasses import asdict

from fastapi import APIRouter, HTTPException

from .api_jobs import job_to_dict
from .catalog import Catalog, Course, norm_name
from .db import DB

_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def resolve_course(catalog: Catalog, course_id, course_name) -> tuple[str | None, str | None]:
    """-> (course_id, course name). course_id wins; a bare name is ensured."""
    if course_id:
        c = catalog.course(course_id)
        if c is None:
            raise HTTPException(422, "ไม่พบวิชานี้")
        return c.id, c.name
    if course_name and str(course_name).strip():
        c = catalog.ensure_course(course_name)
        return c.id, c.name
    return None, None


def course_dict(c: Course, counts: dict | None = None) -> dict:
    n = (counts or {}).get(c.id, {})
    return {**asdict(c), "lecture_count": n.get("lectures", 0), "document_count": n.get("documents", 0)}


def _check(name, color, *, need_name: bool) -> str | None:
    if name is not None or need_name:
        try:
            name = norm_name(name)
        except ValueError:
            raise HTTPException(422, "ต้องใส่ชื่อวิชา") from None
        if len(name) > 80:
            raise HTTPException(422, "ชื่อวิชายาวเกินไป")
    if color is not None and not (isinstance(color, str) and _COLOR.match(color)):
        raise HTTPException(422, "สีไม่ถูกต้อง")
    return name


def make_router(db: DB, catalog: Catalog) -> APIRouter:
    r = APIRouter(prefix="/api/courses")

    def need(cid: str) -> Course:
        c = catalog.course(cid)
        if c is None:
            raise HTTPException(404, "ไม่พบวิชานี้")
        return c

    @r.get("")
    def list_courses(include_archived: int = 0):
        counts = catalog.counts()
        return [course_dict(c, counts) for c in catalog.courses(include_archived=bool(include_archived))]

    @r.post("", status_code=201)
    def create(body: dict):
        name = _check(body.get("name"), body.get("color"), need_name=True)
        try:
            c = catalog.create_course(name, body.get("color"))
        except ValueError:
            raise HTTPException(409, "มีวิชานี้แล้ว") from None
        return course_dict(c)

    @r.get("/{cid}")
    def detail(cid: str):
        c = need(cid)
        d = course_dict(c, catalog.counts())
        d["lectures"] = [job_to_dict(j, db) for j in db.list(course_id=cid, limit=1_000_000)]
        d["documents"] = [asdict(x) for x in catalog.documents(cid)]
        return d

    @r.patch("/{cid}")
    def patch(cid: str, body: dict):
        need(cid)
        name = _check(body.get("name"), body.get("color"), need_name=False)
        arch = body.get("archived")
        if arch is not None and not isinstance(arch, bool):
            raise HTTPException(422, "archived ไม่ถูกต้อง")
        try:
            c = catalog.update_course(cid, name=name, color=body.get("color"), archived=arch)
        except ValueError:
            raise HTTPException(409, "มีวิชานี้แล้ว") from None
        return course_dict(c, catalog.counts())

    @r.delete("/{cid}")
    def delete(cid: str, archive: int = 0):
        need(cid)
        try:
            catalog.delete_course(cid, archive=bool(archive))
        except ValueError:
            raise HTTPException(409, "วิชานี้ยังมีคลาสหรือสไลด์") from None
        return {"ok": True}

    return r
