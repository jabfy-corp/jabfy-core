"""ReAct agent with a scripted model: real bus, VerificationEngine and CoreGuard, no LLM backend."""

import asyncio

from jabfy_bus.config import load_config
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.graphe import config_run, construire_graphe
from app.core.bus_runtime import BusRuntime
from app.core.config import DEFAULT_BUS_CONFIG
from app.core.run_journal import RunJournal
from app.devices.fiche import DOSSIER_FICHES
from app.schemas.simulation import SimulationContext

DOSSIER = DOSSIER_FICHES  # un test peut le remplacer par un dossier de fiches d'essai
NO_PARAMS = {"type": "object", "properties": {}, "additionalProperties": False}
POWER = [{"action": a, "label": a, "params": NO_PARAMS} for a in ("turn_on", "turn_off")]


def device(device_id, kind, room, domain, actions, state=None):
    wire = f"sim_maison_{device_id}"
    return {"id": device_id, "name": device_id, "type": kind, "room_id": room, "room_name": room.title(),
            "state": state or {}, "actions": actions, "sensor_events": [],
            "bus": {"entity_id": f"{domain}.{wire}_state", "domain": domain, "topic": f"zigbee2mqtt/{wire}"}}


def home():
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison",
                 "rooms": [{"id": "salon", "name": "Salon"}, {"id": "entree", "name": "Entrée"}]},
        "devices": [
            device("lamp_1", "on_off_light", "salon", "switch", POWER, {"state": "OFF"}),
            device("lamp_2", "on_off_light", "salon", "switch", POWER),
            device("front_door", "door_lock", "entree", "lock",
                   [{"action": "unlock", "label": "unlock", "params": NO_PARAMS}]),
        ],
    })


class ScriptedModel(FakeMessagesListChatModel):
    calls: int = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def with_structured_output(self, schema, **kwargs):
        raise NotImplementedError


def appel(name, args, call_id="c1"):
    return AIMessage(content="", tool_calls=[{"name": name, "id": call_id, "args": args}])


def commander(*commandes, call_id="c1"):
    return appel("commander", {"explication": "lot", "commandes": [
        {"device_id": d, "action": a, "params": {}, "delay_ms": 0} for d, a in commandes]}, call_id)


class Run:
    def __init__(self, responses, budget=8, plan_actif=True):
        self.context = home()
        self.runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies, fiches_dir=DOSSIER)
        self.sent = []
        self.runtime.execution.register_transport("zigbee", lambda target, payload: self.sent.append(target))
        self.runtime.register_inventory(self.context)
        self.journal = RunJournal()
        self.journal.attach(self.runtime.bus)
        self.journal.create("run", source="prompt", model="m", request="x")
        self.requests = []
        self.runtime.bus.subscribe("command.requested", self.requests.append)
        self.model = ScriptedModel(responses=[AIMessage(content="Je réfléchis."), *responses])
        self.graph = construire_graphe(self.model, self.runtime.bus, self.context, InMemorySaver(),
                                       journal=self.journal, budget_appels=budget, plan_actif=plan_actif, garde=self.runtime.guard)

    def ask(self, text="go"):
        return asyncio.run(self.graph.ainvoke({"messages": [HumanMessage(text)]}, config_run("run")))


def tool_messages(state):
    return [m for m in state["messages"] if isinstance(m, ToolMessage)]


def test_read_only_prompt_publishes_no_command():
    run = Run([appel("lire_etat_appareil", {"device_id": "lamp_1"}), AIMessage(content="Elle est éteinte.")])
    state = run.ask()
    assert run.requests == [] and run.sent == []
    assert "OFF" in tool_messages(state)[0].content
    assert state["statut"] == "no_action"


def test_command_is_executed_through_guard():
    run = Run([commander(("lamp_1", "turn_on")), AIMessage(content="Fait.")])
    state = run.ask()
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]
    assert state["statut"] == "completed"
    assert run.journal.get("run")["steps"][0]["status"] == "executed"


def test_refusal_goes_back_to_model_and_batch_continues():
    run = Run([commander(("front_door", "unlock"), ("lamp_1", "turn_on")),
               AIMessage(content="La porte reste fermée.")])
    state = run.ask()
    retour = tool_messages(state)[0].content
    assert '"verdict": "refusee"' in retour and '"annulees": 0' in retour
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"] and len(run.requests) == 2
    assert state["statut"] == "partial"
    assert state["messages"][-1].content == "La porte reste fermée."


def test_invalid_command_is_not_published():
    run = Run([commander(("lamp_1", "explode")), AIMessage(content="Impossible.")])
    state = run.ask()
    assert run.requests == []
    assert '"verdict": "invalide"' in tool_messages(state)[0].content
    assert run.journal.get("run")["steps"][0]["status"] == "failed"


def test_malformed_batch_is_reported_to_model():
    run = Run([appel("commander", {"explication": "x", "commandes": [
        {"device_id": "lamp_1", "action": "turn_on", "params": {}, "delay_ms": 99999}]}),
        AIMessage(content="Désolé.")])
    state = run.ask()
    assert run.requests == []
    assert "invalide" in tool_messages(state)[0].content


def test_call_budget_stops_the_loop():
    run = Run([appel("lister_pieces", {}, f"c{i}") for i in range(10)], budget=3)
    state = run.ask()
    assert state["statut"] == "stopped" and state["appels_llm"] == 3


def test_repeated_identical_call_stops_the_loop():
    run = Run([appel("lire_etat_appareil", {"device_id": "lamp_1"}, "a"),
               appel("lire_etat_appareil", {"device_id": "lamp_1"}, "b"), AIMessage(content="jamais")])
    state = run.ask()
    assert state["statut"] == "stopped"
    assert len(tool_messages(state)) == 1


def test_unknown_device_read_is_explained_not_raised():
    run = Run([appel("lire_etat_appareil", {"device_id": "ghost"}), AIMessage(content="Inconnu.")])
    state = run.ask()
    assert "Appareil inconnu" in tool_messages(state)[0].content
