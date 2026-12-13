"""Live view of one run: the graph events recorded by the orchestrator, as a replayable SSE stream."""
import asyncio
import json
from typing import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

router = APIRouter(tags=["runs"])


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str, request: Request, after: int = 0) -> StreamingResponse:
    observer = request.app.state.run_observer
    if observer.events(run_id) is None:
        raise HTTPException(404, "Unknown run.")

    async def flux() -> AsyncIterator[str]:
        index = after
        while True:
            for event in observer.events(run_id, index) or []:
                index = event["i"] + 1
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            if observer.finished(run_id) and not observer.events(run_id, index):
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(0.1)

    return StreamingResponse(flux(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/runs/{run_id}/events.json")
async def run_events_json(run_id: str, request: Request) -> list[dict]:
    events = request.app.state.run_observer.events(run_id)
    if events is None:
        raise HTTPException(404, "Unknown run.")
    return events
