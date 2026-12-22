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
