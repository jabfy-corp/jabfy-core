from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from app.main import create_app


def test_speech_uses_final_reply_and_failure_preserves_run():
    app = create_app()
    app.state.tts_url = "http://kokoro"
    journal = app.state.run_journal
    journal.create("demo", source="prompt", model="local", request="Question")
    client = TestClient(app)
    assert client.get("/prompts/unknown/audio").status_code == 404
    assert client.get("/prompts/demo/audio").status_code == 409
    journal.update("demo", status="no_action", reply="La lampe est éteinte.")
    url = client.get("/prompts/demo").json()["audio_url"]

    with patch("app.api.routes_bus.httpx.AsyncClient") as factory:
        service = AsyncMock()
        factory.return_value.__aenter__.return_value = service
        wav = b"RIFF" + bytes(4) + b"WAVEtest"
        service.post.return_value = httpx.Response(200, content=wav, request=httpx.Request("POST", "http://kokoro/speech"))
        assert client.get(url).content == wav
        service.post.assert_awaited_once_with("http://kokoro/speech", content="La lampe est éteinte.".encode(),
                                              headers={"Content-Type": "text/plain; charset=utf-8"})
        service.post.side_effect = httpx.ConnectError("offline")
        assert client.get(url).status_code == 503
        assert client.get("/prompts/demo").json()["reply"] == "La lampe est éteinte."

    app.state.tts_url = ""
    assert "audio_url" not in client.get("/prompts/demo").json()
    assert client.get(url).status_code == 503
