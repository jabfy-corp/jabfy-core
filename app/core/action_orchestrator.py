"""Bus participant (MASTER_PLAN §2.2): situations in, command.requested out.

A single worker consumes a bounded queue, so runs never interleave. The model
only proposes; every command still crosses the VerificationEngine.
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Callable
from uuid import uuid4

from jabfy_bus.core.message import BusMessage
from jabfy_bus.core.types import MessageType
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from openai import OpenAIError

from app.agent.graphe import config_run, construire_graphe

from app.core.bus_runtime import BusRuntime
from app.core.run_journal import RunJournal
from app.core.sanitize import MAX_MESSAGE_LENGTH, sanitize_text, sanitize_tree
from app.schemas.simulation import SimulationContext
from app.simulation.client import SimulationUnavailable

logger = logging.getLogger(__name__)

SENSOR_DOMAIN = "binary_sensor"


@dataclass(frozen=True)
class Job:
    run_id: str
    model: str
    message: str
    conversation_id: str | None = None


class ActionOrchestrator:
    def __init__(
        self,
        runtime: BusRuntime,
        journal: RunJournal,
        *,
        fetch_context: Callable[[], SimulationContext],
        agent_model: Callable[[str], object],
        headless_model: str = "",
        cooldown: float = 30.0,
        queue_size: int = 16,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._agent_model = agent_model
        self._checkpointer = InMemorySaver()
        self._runtime = runtime
        self._journal = journal
        self._fetch_context = fetch_context
        self._headless_model = headless_model
        self._cooldown = cooldown
        self._queue_size = queue_size
        self._clock = clock
        self._queue: asyncio.Queue[Job] | None = None
        self._worker_task: asyncio.Task | None = None
        self._sensor_values: dict[str, object] = {}
        self._sensor_runs: dict[str, float] = {}

    @property
    def bus(self):
        return self._runtime.bus

    def attach(self) -> None:
        for pattern in (MessageType.USER_SITUATION.value, MessageType.TELEMETRY.value,
                        MessageType.STATE_CHANGED.value):
            self.bus.subscribe(pattern, self.on_event, name="action_orchestrator")

    def start(self) -> None:
        self._queue = asyncio.Queue(maxsize=self._queue_size)
        self._worker_task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        if self._worker_task is not None:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass

    def full(self) -> bool:
        return self._queue is None or self._queue.full()

    def on_event(self, message: BusMessage) -> None:
        if message.message_type == MessageType.USER_SITUATION.value:
            model, prompt = message.raw.get("model"), message.raw.get("prompt")
            self._journal.create(message.message_id, source="prompt", model=model, request=prompt)
            self._enqueue(Job(message.message_id, model, prompt, message.raw.get("conversation_id")))
        elif message.entity is not None and message.entity.domain == SENSOR_DOMAIN:
            self._on_sensor(message)

    def _on_sensor(self, message: BusMessage) -> None:
        entity = message.entity
        value = message.value.normalized if message.value else None
        previous = self._sensor_values.get(entity.id)
        self._sensor_values[entity.id] = value
        if previous is None or previous == value or not self._headless_model:
            return
        now = self._clock()
        last = self._sensor_runs.get(entity.id)
        if last is not None and now - last < self._cooldown:
            return
        self._sensor_runs[entity.id] = now
        situation = sanitize_tree({
            "trigger": "sensor", "entity_id": entity.id, "class": entity.entity_class,
            "room": entity.location, "previous": previous, "value": value,
            "time": message.timestamp,
        })
        run_id = str(uuid4())
        self._journal.create(run_id, source="sensor", model=self._headless_model, request=situation)
        self._enqueue(Job(run_id, self._headless_model, json.dumps(situation, ensure_ascii=False)))

    def _enqueue(self, job: Job) -> None:
        try:
            self._queue.put_nowait(job)
        except (AttributeError, asyncio.QueueFull):
            self._journal.update(job.run_id, status="failed", error="The reasoning queue is full.")

    async def _worker(self) -> None:
        while True:
            job = await self._queue.get()
            try:
                await self._run(job)
            except Exception:
                logger.exception("run %s crashed", job.run_id)
                self._journal.update(job.run_id, status="failed", error="Internal error.")

    async def _run(self, job: Job) -> None:
        self._journal.update(job.run_id, status="planning")
        try:
            context = await asyncio.to_thread(self._fetch_context)
        except SimulationUnavailable as exc:
            self._journal.update(job.run_id, status="failed", error=str(exc))
            return
        self._runtime.register_inventory(context)
        graph = construire_graphe(self._agent_model(job.model), self.bus, context, self._checkpointer,
                                  journal=self._journal, contexte_courant=self._fetch_context,
                                  garde=self._runtime.guard)
        self._journal.update(job.run_id, status="running")
        try:
            state = await graph.ainvoke(
                {"messages": [HumanMessage(sanitize_text(job.message, MAX_MESSAGE_LENGTH, multiline=True))]},
                config_run(job.run_id, job.conversation_id),
            )
        except OpenAIError:
            self._journal.update(job.run_id, status="failed", error="The model backend is unavailable.")
            return
        status = state["statut"]
        if status == "stopped":
            self._journal.update(job.run_id, status="failed", error=state["messages"][-1].content)
        else:
            self._journal.update(job.run_id, status=status,
                                 reponse=state.get("reponse"))
