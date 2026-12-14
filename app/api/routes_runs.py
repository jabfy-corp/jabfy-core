"""Live view of one run: the graph events recorded by the orchestrator, as a replayable SSE stream."""
import asyncio
import json
from typing import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.agent.graphe import structure_graphe
from app.core.run_journal import TERMINAL

router = APIRouter(tags=["runs"])


def stream_run(request: Request, run_id: str, after: int = 0, first: dict | None = None) -> StreamingResponse:
    """Replay then follow the events of a run as SSE. `first` is an optional opening frame (no index).
    The stream also ends when the journal says the run is over and nothing more is coming (run stopped before the graph)."""
    observer = request.app.state.run_observer
    journal = request.app.state.run_journal

    async def flux() -> AsyncIterator[str]:
        index = after
        if first is not None:
            yield f"data: {json.dumps(first, ensure_ascii=False)}\n\n"
        while True:
            for event in observer.events(run_id, index) or []:
                index = event["i"] + 1
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            if not observer.events(run_id, index):
                if observer.finished(run_id) or journal.status(run_id) in TERMINAL:
                    return
            if await request.is_disconnected():
                return
            await asyncio.sleep(0.1)

    return StreamingResponse(flux(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str, request: Request, after: int = 0) -> StreamingResponse:
    if request.app.state.run_observer.events(run_id) is None:
        raise HTTPException(404, "Unknown run.")
    return stream_run(request, run_id, after)


@router.get("/runs/{run_id}/events.json")
async def run_events_json(run_id: str, request: Request) -> list[dict]:
    events = request.app.state.run_observer.events(run_id)
    if events is None:
        raise HTTPException(404, "Unknown run.")
    return events


@router.get("/agent/graph")
async def agent_graph() -> dict:
    """Structure of the agent graph (nodes, edges, guard subgraph unfolded), read from the compiled LangGraph."""
    return structure_graphe()
