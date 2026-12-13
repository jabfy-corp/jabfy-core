"""Live trace of a graph run: the orchestrator feeds it while the real graph executes (astream),
and GET /runs/{id}/events replays then follows it. Memory only, bounded."""
import json
import time
from collections import OrderedDict
from typing import Any

from langchain_core.messages import BaseMessage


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
