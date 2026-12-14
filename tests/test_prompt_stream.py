"""POST /prompt/stream : la demande part comme /prompt, puis les événements du run arrivent en SSE."""

import json
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from test_headless import home_context, quinconce


@pytest.fixture
def api():
    with patch("app.main.build_llm_client", return_value=Mock()):
        app = create_app()
    app.state.simulation_client = Mock()
    app.state.simulation_client.fetch_context.side_effect = home_context
    app.state.llm_client.propose.return_value = quinconce()
    app.state.bus_runtime.execution.register_transport("zigbee", lambda target, payload: None)
    with TestClient(app) as client:
        yield client, app


def frames(response):
    return [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]


def test_stream_opens_with_the_prompt_id_and_ends_with_the_run(api):
    client, app = api
    with client.stream("POST", "/prompt/stream", json={"model": "m", "prompt": "allume le salon"}) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        received = frames(response)
    assert received[0]["kind"] == "accepte"
    prompt_id = received[0]["prompt_id"]
    assert app.state.run_journal.get(prompt_id)["status"] in {"completed", "partial", "failed", "no_action", "rejected"}


def test_stream_relays_the_observer_events_in_order_until_fin(api):
    client, app = api
    observer = app.state.run_observer
    observer.emit("fixe", "debut", etat={})
    observer.emit("fixe", "tache_debut", noeud="reflechir", tache="t1", chemin=[])
    observer.emit("fixe", "fin", statut="completed", verdicts=[], message_final="Fait.")
    with client.stream("GET", "/runs/fixe/events") as response:
        received = frames(response)
    assert [e["kind"] for e in received] == ["debut", "tache_debut", "fin"]
    assert [e["i"] for e in received] == [0, 1, 2]


def test_stream_is_refused_when_the_orchestrator_is_full(api):
    client, app = api
    app.state.action_orchestrator.full = lambda: True
    response = client.post("/prompt/stream", json={"model": "m", "prompt": "x"})
    assert response.status_code == 429


def test_stream_rejects_an_empty_prompt(api):
    client, _ = api
    assert client.post("/prompt/stream", json={"model": "m", "prompt": ""}).status_code == 422
