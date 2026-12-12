"""The orchestrator runs the agent graph when JABFY_AGENT_MODE is 'graphe'."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from jabfy_bus.config import load_config  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from app.core.action_orchestrator import ActionOrchestrator, Job  # noqa: E402
from app.core.bus_runtime import BusRuntime  # noqa: E402
from app.core.config import DEFAULT_BUS_CONFIG  # noqa: E402
from app.core.run_journal import RunJournal  # noqa: E402
from test_agent_react import ScriptedModel, commander, home  # noqa: E402


def run_job(responses):
    runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies)
    sent = []
    runtime.execution.register_transport("zigbee", lambda target, payload: sent.append(target))
    journal = RunJournal()
    journal.attach(runtime.bus)
    model = ScriptedModel(responses=[AIMessage(content="Je réfléchis."), *responses])
    orchestrator = ActionOrchestrator(
        runtime, journal, fetch_context=home, llm_client=lambda: None, llm_timeout=5,
        agent_mode="graphe", agent_model=lambda name: model,
    )
    journal.create("r1", source="prompt", model="m", request="x")
    asyncio.run(orchestrator._run(Job("r1", "m", "Allume le salon")))
    return journal.get("r1"), sent


def test_graph_mode_completes_a_run():
    run, sent = run_job([commander(("lamp_1", "turn_on")), AIMessage(content="Fait.")])
    assert run["status"] == "completed" and run["explanation"] == "Je réfléchis."
    assert run["steps"][0]["status"] == "executed" and len(sent) == 1


def test_graph_mode_refusal_ends_partial():
    run, sent = run_job([commander(("front_door", "unlock")), AIMessage(content="Refusé.")])
    assert run["status"] == "partial" and run["finished_at"] is not None
    assert run["steps"][0]["status"] == "rejected" and sent == []
