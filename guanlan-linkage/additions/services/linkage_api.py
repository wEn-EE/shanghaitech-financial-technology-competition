"""Read-only linkage endpoint for local and gateway deployments."""
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic_core import to_json
from starlette.concurrency import run_in_threadpool

from . import catalog, linkage, security

router = APIRouter(prefix="/api/context", dependencies=[Depends(security.principal)])


@router.get("/linkage")
async def asset_linkage(
    request: Request,
    as_of: str = Query(min_length=11, max_length=40),
    a: str = Query("SPX.GI", min_length=1, max_length=40),
    b: str = Query("000300.SH", min_length=1, max_length=40),
    window: int = 20,
):
    clock = catalog.cutoff(as_of)
    book = request.app.state.linkage_book
    data = book.read(clock, a, b, window) if book else None
    if data is None:
        data = await run_in_threadpool(linkage.snapshot, clock, a, b, window)
    return Response(to_json(data), media_type="application/json")


@router.get("/linkage/article/{record_id}")
def article(record_id: int, as_of: str = Query(min_length=11, max_length=40)):
    from fastapi import HTTPException
    clock = catalog.cutoff(as_of)
    rows = catalog.rows("market", """
        SELECT d.id, d.source_id, f.path, d.publisher, d.title, d.body,
               d.published_at, d.available_at
        FROM document d JOIN source_file f ON d.source_id=f.id
        WHERE d.kind='news' AND d.id=? AND d.published_at<=? AND d.available_at<=?
        """, (record_id, clock, clock))
    if not rows:
        raise HTTPException(404, "此时点尚无该新闻记录")
    row = rows[0]
    row["body"] = linkage.plain(row["body"])
    return row


@router.get("/linkage/quotes")
def quotes(a: str, b: str, start: str, end: str, as_of: str = Query(min_length=11, max_length=40)):
    from fastapi import HTTPException
    clock = catalog.cutoff(as_of)
    if a == b or start >= end:
        raise HTTPException(422, "请选择两个标的及起止日")
    rows = catalog.rows("market", """
        SELECT p.asset_id, a.name, a.field, p.date, p.value, p.available_at, p.source_id, f.path
        FROM price p JOIN asset a ON p.asset_id=a.asset_id JOIN source_file f ON f.id=p.source_id
        WHERE p.asset_id IN (?,?) AND p.date IN (?,?) AND p.available_at<=? AND p.date<=?
        ORDER BY p.asset_id,p.date
        """, (a, b, start, end, clock, clock[:10]))
    if len(rows) != 4:
        raise HTTPException(404, "此时点尚无完整的四条报价")
    return {"as_of": clock, "items": rows}
