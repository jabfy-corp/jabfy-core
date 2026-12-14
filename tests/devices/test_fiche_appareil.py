"""Fiche d'appareil : les droits donnés par l'utilisateur deviennent des règles du guard."""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from jabfy_bus.config import load_config
from langchain_core.messages import AIMessage
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parents[1] / "agent"))

from app.core.action_orchestrator import ActionOrchestrator, Job  # noqa: E402
from app.core.bus_runtime import BusRuntime  # noqa: E402
from app.core.config import DEFAULT_BUS_CONFIG  # noqa: E402
from app.core.run_journal import RunJournal  # noqa: E402
from app.devices.fiche import Fiche, charger_fiches  # noqa: E402
from app.devices.regles import regles_des_fiches  # noqa: E402
from app.schemas.simulation import SimulationContext  # noqa: E402
from test_agent_react import ScriptedModel, appel, commander  # noqa: E402

ACTIONS = ("turn_on", "turn_off", "toggle", "set_brightness", "set_color")
NO_PARAMS = {"type": "object", "properties": {}, "additionalProperties": False}
BRIGHTNESS = {"type": "object", "required": ["brightness"], "additionalProperties": False,
              "properties": {"brightness": {"type": "integer", "minimum": 0, "maximum": 100}}}
CHANNEL = {"type": "integer", "minimum": 0, "maximum": 255}
COLOR = {"type": "object", "required": ["color"], "additionalProperties": False,
         "properties": {"color": {"type": "object", "required": ["r", "g", "b"],
                                  "additionalProperties": False,
                                  "properties": {"r": CHANNEL, "g": CHANNEL, "b": CHANNEL}}}}
PARAMS = {"set_brightness": BRIGHTNESS, "set_color": COLOR}


def fiche_dict(droits):
    return {
        "@context": "https://www.w3.org/2022/wot/td/v1.1", "id": "salon_rgb",
        "title": "Ampoule RGB du salon", "@type": "rgb_bulb",
        "actions": {name: {"title": name, "rights": {"mode": mode}} for name, mode in droits.items()},
    }


TOUT_AUTONOME = {name: "autonome" for name in ACTIONS}


def home():
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "salon", "name": "Salon"}]},
        "devices": [{
            "id": "salon_rgb", "name": "Ampoule", "type": "rgb_bulb", "room_id": "salon",
            "room_name": "Salon", "state": {}, "sensor_events": [],
            "actions": [{"action": a, "label": a, "params": PARAMS.get(a, NO_PARAMS)} for a in ACTIONS],
            "bus": {"entity_id": "switch.sim_maison_salon_rgb_state", "domain": "switch",
                    "topic": "zigbee2mqtt/sim_maison_salon_rgb"},
        }],
    })


def ecrire(dossier, droits):
    (dossier / "ampoule.json").write_text(json.dumps(fiche_dict(droits)))
    return dossier


def lancer(dossier, *reponses):
    runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies, fiches_dir=dossier)
    envoyes = []
    runtime.execution.register_transport("zigbee", lambda target, payload: envoyes.append(target))
    journal = RunJournal()
    journal.attach(runtime.bus)
    modele = ScriptedModel(responses=[AIMessage(content="Je réfléchis."), *reponses])
    orchestrateur = ActionOrchestrator(runtime, journal, fetch_context=home,
                                       agent_model=lambda nom: modele)
    journal.create("r1", source="prompt", model="m", request="x")
    asyncio.run(orchestrateur._run(Job("r1", "m", "Mets la LED en rouge")))
    return journal.get("r1"), envoyes, runtime


def commander_avec_params(action, params):
    return appel("commander", {"explication": "lot", "commandes": [
        {"device_id": "salon_rgb", "action": action, "params": params, "delay_ms": 0}]}, "c1")


def decisions(regles):
    return {(r.effect, a) for r in regles for a in r.actions}


def test_fiche_invalide_refusee():
    for cassee in (
        {**fiche_dict(TOUT_AUTONOME), "id": ""},
        fiche_dict({"set_color": "toujours"}),
        {**fiche_dict(TOUT_AUTONOME), "actions": {}},
        {**fiche_dict(TOUT_AUTONOME), "inconnu": 1},
    ):
        with pytest.raises(ValidationError):
            Fiche.model_validate(cassee)


def test_confirmer_est_accepte_par_le_schema():
    assert Fiche.model_validate(fiche_dict({"set_color": "confirmer"})).actions["set_color"].rights.mode == "confirmer"


def test_dossier_avec_fiche_invalide_leve_une_erreur(tmp_path):
    (tmp_path / "x.json").write_text('{"id": ""}')
    with pytest.raises(ValidationError):
        charger_fiches(tmp_path)


def test_action_jamais_donne_un_deny_explicite():
    regles = regles_des_fiches([Fiche.model_validate(fiche_dict({**TOUT_AUTONOME, "set_color": "jamais"}))], home())
    assert ("deny", "set_color") in decisions(regles)
    assert ("allow", "set_color") not in decisions(regles)


def test_action_non_couverte_donne_un_deny_explicite():
    regles = regles_des_fiches([Fiche.model_validate(fiche_dict({"turn_on": "autonome"}))], home())
    assert {("deny", a) for a in ("turn_off", "toggle", "set_brightness", "set_color")} <= decisions(regles)
    assert ("allow", "turn_on") in decisions(regles)


def test_action_autonome_donne_un_allow():
    regles = regles_des_fiches([Fiche.model_validate(fiche_dict(TOUT_AUTONOME))], home())
    assert decisions(regles) == {("allow", a) for a in ACTIONS}


def test_confirmer_donne_un_allow_avec_confirmation_exigee():
    regles = regles_des_fiches([Fiche.model_validate(fiche_dict({**TOUT_AUTONOME, "toggle": "confirmer"}))], home())
    assert ("allow", "toggle") in decisions(regles) and ("deny", "toggle") not in decisions(regles)
    assert {r.actions[0] for r in regles if r.require_confirmation} == {"toggle"}


def test_fiche_d_un_appareil_absent_est_ignoree():
    fiche = fiche_dict(TOUT_AUTONOME) | {"id": "autre"}
    assert regles_des_fiches([Fiche.model_validate(fiche)], home()) == []


def test_fiche_du_depot_couvre_toutes_les_actions_de_l_ampoule():
    fiches = charger_fiches(Path(__file__).parents[2] / "config" / "devices")
    assert {f.id for f in fiches} == {"salon_rgb", "salon_prise"}
    assert set(next(f for f in fiches if f.id == "salon_rgb").actions) == set(ACTIONS)


def test_toggle_jamais_refuse_malgre_bus_json(tmp_path):
    droits = {**TOUT_AUTONOME, "toggle": "jamais"}
    run, envoyes, runtime = lancer(ecrire(tmp_path, droits), commander(("salon_rgb", "toggle")),
                                   AIMessage(content="Refusé."))
    assert runtime.verification.decisions[-1].policy == "guard:EXPLICIT_DENY"
    assert envoyes == []


def test_sans_fiche_le_comportement_reste_celui_de_bus_json(tmp_path):
    run, envoyes, _ = lancer(tmp_path, commander(("salon_rgb", "toggle")), AIMessage(content="Fait."))
    assert run["steps"][0]["status"] == "executed" and len(envoyes) == 1


def test_mets_la_led_en_rouge_est_refuse_en_explicit_deny(tmp_path):
    droits = {**TOUT_AUTONOME, "set_color": "jamais"}
    rouge = {"color": {"r": 255, "g": 0, "b": 0}}
    run, envoyes, runtime = lancer(ecrire(tmp_path, droits),
                                   commander_avec_params("set_color", rouge), AIMessage(content="Refusé."))
    etape = run["steps"][0]
    assert etape["status"] == "rejected" and envoyes == []
    assert "explicit deny" in etape["reason"].lower() and "fiche_salon_rgb_set_color_deny" in etape["reason"]
    assert runtime.verification.decisions[-1].policy == "guard:EXPLICIT_DENY"
    print("JOURNAL:", json.dumps({k: etape[k] for k in ("device_id", "action", "params", "status", "reason")}))


def test_la_fiche_est_relue_a_chaque_run(tmp_path):
    rouge = {"color": {"r": 255, "g": 0, "b": 0}}
    runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies, fiches_dir=ecrire(tmp_path, TOUT_AUTONOME))
    runtime.register_inventory(home())
    assert all(r.effect == "allow" for r in runtime.guard.policies.rules if r.id.startswith("fiche_"))
    ecrire(tmp_path, {**TOUT_AUTONOME, "set_color": "jamais"})
    runtime.register_inventory(home())
    assert any(r.effect == "deny" for r in runtime.guard.policies.rules if r.id.startswith("fiche_"))
