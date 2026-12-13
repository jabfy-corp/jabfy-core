"""Starting contract for the LangGraph agent (issue #24): the guard node is the only bus publisher."""

import asyncio

from jabfy_bus.config import load_config
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_config

from app.core.bus_runtime import BusRuntime
from app.core.config import DEFAULT_BUS_CONFIG
from app.schemas.simulation import SimulationContext

NO_PARAMS = {"type": "object", "properties": {}, "additionalProperties": False}


def home_context():
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "salon", "name": "Salon"}]},
        "devices": [{
            "id": "lamp_1", "name": "lamp_1", "type": "on_off_light", "room_id": "salon",
            "room_name": "Salon", "state": {}, "sensor_events": [],
            "actions": [{"action": action, "label": action, "params": NO_PARAMS}
                        for action in ("turn_on", "turn_off")],
            "bus": {"entity_id": "switch.sim_maison_lamp_1_state", "domain": "switch",
                    "topic": "zigbee2mqtt/sim_maison_lamp_1"},
        }],
    })


class ScriptedModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self

    def with_structured_output(self, schema, **kwargs):
        raise NotImplementedError


def current_node():
    try:
        namespace = get_config()["metadata"].get("langgraph_checkpoint_ns", "")
    except RuntimeError:
        return None
    return namespace.split(":")[0]


def test_only_guard_node_publishes_on_bus():
    from app.agent.graphe import construire_graphe

    context = home_context()
    runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies)
    runtime.execution.register_transport("zigbee", lambda target, payload: None)
    runtime.register_inventory(context)
    publishers = []
    publish = runtime.bus.publish

    def recording_publish(message):
        if message.message_type.startswith("command."):
            publishers.append(current_node())
        return publish(message)

    runtime.bus.publish = recording_publish
    model = ScriptedModel(responses=[
        AIMessage(content="Je vais allumer la lampe du salon."),
        AIMessage(content="", tool_calls=[{
            "name": "commander", "id": "call_1",
            "args": {"explication": "Allumer le salon", "commandes": [
                {"device_id": "lamp_1", "action": "turn_on", "params": {}, "delay_ms": 0}]},
        }]),
        AIMessage(content="Le salon est allumé."),
    ])

    graphe = construire_graphe(model, runtime.bus, context, InMemorySaver())
    assert "guard" in graphe.get_graph().nodes

    config = {"configurable": {"thread_id": "test"}, "recursion_limit": 12}
    asyncio.run(graphe.ainvoke({"messages": [HumanMessage("Allume le salon")]}, config))

    assert publishers, "the agent never published a command"
    assert set(publishers) == {"guard"}
