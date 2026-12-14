import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

sys.path.insert(0, str(Path(__file__).parent))
import test_agent_react  # noqa: E402
from test_agent_react import NO_PARAMS, POWER, Run, SimulationContext, appel, device, tool_messages  # noqa: E402

from app.agent.conversion import pourcentage_vers_echelle  # noqa: E402

LUMINOSITE = {"type": "object", "additionalProperties": False, "required": ["brightness"],
              "properties": {"brightness": {"type": "integer", "minimum": 0, "maximum": 254}}}
DIMMER = [*POWER, {"action": "set_brightness", "label": "set_brightness", "params": LUMINOSITE}]


def maison_dimmer():
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "chambre", "name": "Chambre"}]},
        "devices": [device("lamp_chambre", "dimmable_light", "chambre", "light", DIMMER,
                           {"state": "OFF", "brightness": 0})],
    })


@pytest.mark.parametrize("pct, attendu", [(0, 0), (1, 3), (25, 64), (50, 127), (75, 191), (100, 254), (50.0, 127)])
def test_pourcentage_vers_echelle(pct, attendu):
    assert pourcentage_vers_echelle(pct, 254) == attendu


def test_echelle_autre_que_254():
    assert pourcentage_vers_echelle(50, 100) == 50
    assert pourcentage_vers_echelle(100, 255) == 255


@pytest.mark.parametrize("pct", [-1, 101, 100.1, float("nan"), "50", None, True])
def test_pourcentage_invalide_refuse(pct):
    with pytest.raises(ValueError):
        pourcentage_vers_echelle(pct, 254)


def lot(params):
    return appel("commander", {"explication": "x", "commandes": [
        {"device_id": "lamp_chambre", "action": "set_brightness", "params": params, "delay_ms": 0}]})


def lancer(monkeypatch, params):
    monkeypatch.setattr(test_agent_react, "home", maison_dimmer)
    run = Run([lot(params), AIMessage(content="Fait.")])
    state = run.ask()
    return run, state


def test_commander_convertit_50_pourcent_en_127(monkeypatch):
    run, state = lancer(monkeypatch, {"brightness_pct": 50})
    assert len(run.requests) == 1
    assert run.requests[0].command["params"] == {"brightness": 127}
    assert '"verdict": "executee"' in tool_messages(state)[0].content


def test_commander_refuse_pourcentage_hors_bornes(monkeypatch):
    run, state = lancer(monkeypatch, {"brightness_pct": 150})
    assert run.requests == []
    assert '"verdict": "invalide"' in tool_messages(state)[0].content


def test_commander_laisse_brightness_brut_inchange(monkeypatch):
    run, _ = lancer(monkeypatch, {"brightness": 76})
    assert run.requests[0].command["params"] == {"brightness": 76}
