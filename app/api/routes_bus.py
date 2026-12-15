"""Headless entry points (MASTER_PLAN §2.4): a prompt becomes a bus situation."""

from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from jabfy_bus.core.message import new_message
from jabfy_bus.core.types import MessageType, TrustLevel

from app.schemas.simulation import ProposalRequest

router = APIRouter(tags=["bus"])


@router.post("/prompt", status_code=202)
async def prompt(payload: ProposalRequest, request: Request) -> dict[str, str]:
    if request.app.state.action_orchestrator.full():
        raise HTTPException(429, "Too many runs in progress.")
    situation = new_message(
        MessageType.USER_SITUATION, adapter="core_api", protocol="http",
        trust_level=TrustLevel.INTERNAL,
        raw={"prompt": payload.prompt, "model": payload.model},
    )
    request.app.state.bus_runtime.bus.publish(situation)
    return {"prompt_id": situation.message_id}


@router.get("/prompts/{prompt_id}")
async def prompt_run(prompt_id: str, request: Request) -> dict[str, Any]:
    run = request.app.state.run_journal.get(prompt_id)
    if run is None:
        raise HTTPException(404, "Unknown prompt.")
    if run.get("reply") and request.app.state.tts_url:
        run["audio_url"] = f"/prompts/{prompt_id}/audio"
    return run


@router.get("/tts/health")
async def tts_health(request: Request) -> dict[str, bool]:
    url = request.app.state.tts_url
    if not url:
        return {"available": False}
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            response = await client.get(f"{url}/health")
        return {"available": response.is_success}
    except httpx.HTTPError:
        return {"available": False}


@router.get("/prompts/{prompt_id}/audio", response_class=Response)
async def prompt_audio(prompt_id: str, request: Request) -> Response:
    run = request.app.state.run_journal.get(prompt_id)
    if run is None:
        raise HTTPException(404, "Unknown prompt.")
    if not run.get("reply"):
        raise HTTPException(409, "This prompt has no text reply yet.")
    url = request.app.state.tts_url
    if not url:
        raise HTTPException(503, "Speech synthesis is disabled.")
    try:
        async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
            response = await client.post(f"{url}/speech", content=run["reply"].encode(),
                                         headers={"Content-Type": "text/plain; charset=utf-8"})
            response.raise_for_status()
    except httpx.HTTPError as error:
        raise HTTPException(503, "Speech synthesis is unavailable.") from error
    if not response.content.startswith(b"RIFF") or response.content[8:12] != b"WAVE":
        raise HTTPException(502, "Speech service returned invalid audio.")
    return Response(response.content, media_type="audio/wav", headers={"Cache-Control": "private, no-store"})


@router.get("/state")
async def state(request: Request) -> dict[str, Any]:
    runtime = request.app.state.bus_runtime
    return {
        "mqtt_connected": runtime.connected,
        "entities": [
            {"id": record.entity_id, "domain": record.domain, "class": record.entity_class,
             "location": record.location, "last_value": record.last_value,
             "last_seen": record.last_seen}
            for record in runtime.registry.list()
        ],
    }


@router.get("/audit/verify")
async def audit_verify(request: Request) -> dict[str, Any]:
    audit = request.app.state.bus_runtime.audit
    return {"verified": audit.verify(), "records": len(audit)}
