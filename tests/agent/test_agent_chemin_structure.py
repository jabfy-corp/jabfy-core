"""Real structured path, no fallback: a plan and a final answer both come from with_structured_output."""
import sys
from pathlib import Path

from langchain_core.messages import AIMessage

sys.path.insert(0, str(Path(__file__).parent))
import test_agent_react  # noqa: E402
from test_agent_plan import ModelePlan, cible, plan  # noqa: E402
from test_agent_react import NO_PARAMS, POWER, Run, SimulationContext, appel, commander, device  # noqa: E402

from app.agent.reponse import ReponseAgent, SortieModele  # noqa: E402


def maison():
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison",
                 "rooms": [{"id": "salon", "name": "Salon"}, {"id": "entree", "name": "Entrée"}]},
        "devices": [
            device("lamp_1", "on_off_light", "salon", "switch", POWER, {"state": "OFF"}),
            device("front_door", "door_lock", "entree", "lock",
                   [{"action": "unlock", "label": "unlock", "params": NO_PARAMS}]),
            device("thermo", "thermostat", "salon", "climate", [],
                   {"local_temperature": 21.5, "humidity": 45, "battery": 80}),
        ],
    })


def test_deux_commandes_un_refus_du_guard_deux_lectures_chainees(monkeypatch):
    demande = "Allume lamp_1, déverrouille la porte, puis dis-moi la température du thermostat et l'état de lamp_1."
    modele_plan = plan("commander", [cible("lamp_1", "turn_on"), cible("front_door", "unlock"),
                                      cible("thermo", "lire_etat")])
    sortie = SortieModele(message="Lampe allumée, porte refusée. Il fait 21,5 °C.", question=None)
    monkeypatch.setattr(test_agent_react, "home", maison)
    monkeypatch.setattr(test_agent_react, "ScriptedModel", lambda **kw: ModelePlan(plan=modele_plan, sortie=sortie, **kw))
    run = Run([])
    run.model.responses = [commander(("lamp_1", "turn_on"), ("front_door", "unlock")),
                           appel("lire_etat_appareil", {"device_id": "thermo"}, "c2"),
                           appel("lire_etat_appareil", {"device_id": "lamp_1"}, "c3"),
                           AIMessage(content="brouillon libre")]
    state = run.ask(demande)
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert state["plan"]["intention"] == "commander" and state["appels_llm"] == 5
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]
    assert reponse.statut == "refuse"
    resultats = [(a.device_id, a.action, a.resultat) for a in reponse.appareils]
    assert resultats == [("lamp_1", "turn_on", "executee"), ("front_door", "unlock", "refusee"),
                         ("thermo", "lire_etat", "lu"), ("lamp_1", "lire_etat", "lu")]
    assert reponse.appareils[1].raison
    assert reponse.message == sortie.message
    assert not any(a.grandeur in ("humidité", "batterie") for a in reponse.appareils)
