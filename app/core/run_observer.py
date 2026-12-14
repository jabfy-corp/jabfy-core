"""Live trace of a graph run: the orchestrator feeds it while the real graph executes (astream),
and GET /runs/{id}/events replays then follows it. Memory only, bounded."""
import json
import time
from collections import OrderedDict
from typing import Any

import copy

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages

from app.agent.etat import etapes_du_tour


def jsonable(value: Any) -> Any:
    if isinstance(value, BaseMessage):
        return {"type": value.type, "name": getattr(value, "name", None), "content": value.content,
                "tool_calls": getattr(value, "tool_calls", None) or []}
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    try:
        return json.loads(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return str(value)


class RunObserver:
    def __init__(self, limit: int = 50) -> None:
        self._runs: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self._limit = limit

    def emit(self, run_id: str, kind: str, **data: Any) -> None:
        events = self._runs.setdefault(run_id, [])
        events.append({"i": len(events), "t": time.time(), "kind": kind, **jsonable(data)})
        while len(self._runs) > self._limit:
            self._runs.popitem(last=False)

    def events(self, run_id: str, after: int = 0) -> list[dict[str, Any]] | None:
        events = self._runs.get(run_id)
        return None if events is None else events[after:]

    def finished(self, run_id: str) -> bool:
        events = self._runs.get(run_id) or []
        return bool(events) and events[-1]["kind"] == "fin"


_REDUCTEURS = {"messages": add_messages, "etapes": etapes_du_tour}


class SuiviEtat:
    """Full agent state rebuilt on the server from the « updates » stream, one copy per graph level.
    The guard subgraph works on its own copy: its final output reaches the parent as one update of the guard node."""

    def __init__(self, initial: dict[str, Any]) -> None:
        self._etats: dict[tuple, dict[str, Any]] = {(): copy.deepcopy(initial)}

    def etat(self, chemin: tuple = ()) -> dict[str, Any]:
        return self._etats.get(chemin) or self._etats[()]

    def appliquer(self, chemin: tuple, maj: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        if chemin not in self._etats:
            self._etats[chemin] = copy.deepcopy(self._etats[()])
        etat = self._etats[chemin]
        champs = []
        for cle, valeur in maj.items():
            reducteur = _REDUCTEURS.get(cle)
            etat[cle] = reducteur(etat.get(cle) or [], valeur) if reducteur else valeur
            champs.append(cle)
        if chemin:
            return etat, champs
        for autre in [c for c in self._etats if c]:
            del self._etats[autre]
        return etat, champs
