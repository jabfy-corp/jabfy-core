"""The live view is fed by the real graph run (astream, tasks + updates, subgraphs): nodes, guard included."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from jabfy_bus.config import load_config  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from app.agent.outils import creer_modele, priorite_du_moment  # noqa: E402
from app.core.action_orchestrator import ActionOrchestrator, Job  # noqa: E402
from app.core.bus_runtime import BusRuntime  # noqa: E402
from app.core.config import DEFAULT_BUS_CONFIG  # noqa: E402
from app.core.run_journal import RunJournal  # noqa: E402
from app.core.run_observer import RunObserver  # noqa: E402
from test_agent_react import ScriptedModel, commander, home  # noqa: E402


def run_observed(responses):
    runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies)
    sent = []
    runtime.execution.register_transport("zigbee", lambda target, payload: sent.append(target))
    journal = RunJournal()
    journal.attach(runtime.bus)
    observer = RunObserver()
    model = ScriptedModel(responses=[AIMessage(content="Je réfléchis."), *responses])
    orchestrator = ActionOrchestrator(
        runtime, journal, fetch_context=home, llm_client=lambda: None, llm_timeout=5,
        agent_mode="graphe", agent_model=lambda name: model, observer=observer,
    )
    journal.create("r1", source="prompt", model="m", request="x")
    asyncio.run(orchestrator._run(Job("r1", "m", "Allume le salon")))
    return observer.events("r1"), sent


def test_events_follow_the_real_nodes_guard_included():
    events, sent = run_observed([commander(("lamp_1", "turn_on")), AIMessage(content="Fait.")])
    started = [(e["noeud"], e["chemin"]) for e in events if e["kind"] == "tache_debut"]
    names = [name for name, _ in started]
    assert names[:3] == ["contexte", "reflechir", "trouver"]
    assert "guard" in names and "repondre" in names
    assert any(path == ["guard"] for _, path in started), "inner guard nodes must be streamed (subgraphs)"
    assert events[-1]["kind"] == "fin" and events[-1]["statut"] == "completed"
    assert events[-1]["verdicts"] and len(sent) == 1


def test_every_started_task_ends():
    events, _ = run_observed([commander(("lamp_1", "turn_on")), AIMessage(content="Fait.")])
    debuts = {e["tache"] for e in events if e["kind"] == "tache_debut"}
    fins = {e["tache"] for e in events if e["kind"] == "tache_fin"}
    assert debuts == fins


def test_priority_by_day_and_night():
    assert priorite_du_moment("auto", 12) == "fond"
    assert priorite_du_moment("auto", 2) == "idle"
    assert priorite_du_moment("auto", 22) == "idle"
    assert priorite_du_moment("fond", 2) == "fond"


def test_model_sends_priority_header_only_when_asked():
    avec = creer_modele("m", "http://x/v1", "k", priorite="auto")
    sans = creer_modele("m", "http://x/v1", "k")
    assert "X-Task-Priority" in avec.default_headers
    assert "X-Task-Priority" not in (sans.default_headers or {})
