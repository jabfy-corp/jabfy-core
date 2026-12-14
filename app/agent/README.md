# `app/agent` — LangGraph agent (issue #24)

Empty skeleton. Architecture **B**: a ReAct loop with a visible `guard` node, built step by step from
the 3-node loop (A). State, tools and the guard live in their own files so that a plan-then-execute
graph (C) could reuse them: only `graphe.py` would change.

```mermaid
flowchart TD
    S([START<br/>thread_id = conversation_id]) --> M[modele<br/>LLM + tools]
    M -->|lire_maison| L[lecture<br/>read-only inventory]
    L --> M
    M -->|agir| V[validation<br/>schema + inventory]
    V -- invalid --> M
    V -- ok --> G{guard<br/>ONLY node that publishes<br/>command.requested}
    G -- allow: executed --> M
    G -- deny --> R
    G -- confirm --> C[[confirmation<br/>interrupt only]]
    C -- yes --> G
    C -- no --> R
    M -->|no tool_call| R[repondre<br/>answer + real result]
    M -->|budget exceeded<br/>or repeated call| R
    R --> Z([END])
```

| File | Role |
|---|---|
| `etat.py` | Agent state shared by nodes |
| `outils.py` | Tool schemas (`lire_maison`, `agir`), no bus access |
| `guard.py` | `guard` (sole publisher) and `confirmation` nodes, reusable by C |
| `noeuds.py` | `modele`, `lecture`, `validation`, `repondre` |
| `routes.py` | Routing functions for conditional edges |
| `graphe.py` | `construire_graphe(modele, bus, contexte, checkpointer)` |
| `prompt.py` | System prompt |

## Steps (each one can be shown on its own)

1. Loop A with `InMemorySaver` and `lire_maison` only: "Which light is on?" answers correctly.
2. Move the guard into its own node, add `validation` and `agir`: "Turn on the living room" runs, a
   denial ends with a "refused" answer. `tests/agent/test_agent_guard.py` must then pass: remove its
   `xfail` marker (it is `strict`, so CI turns red as soon as it passes with the marker still there).
3. Budget and stops: explicit `recursion_limit`, counters, repeated-call detection.
4. Wire into Core behind a setting (`oneshot` | `graphe`), `conversation_id`, `answer`.
5. `AsyncSqliteSaver`: memory survives a restart (adds `langgraph-checkpoint-sqlite`).
6. `confirmation` once the guard `confirm` status is merged.

## Three traps

- **`recursion_limit`**: the default in langgraph 1.2 is 10 007, not 25. Always pass it explicitly in the
  call config, and stop earlier through the state budget.
- **Replay after `interrupt`**: the whole node runs again on resume. Never put `interrupt()` in the node
  that publishes, or the command is sent twice. The `confirmation` node only interrupts.
- **Async checkpointer**: Core runs on asyncio, so use `ainvoke` and `AsyncSqliteSaver`; the synchronous
  `SqliteSaver` raises `NotImplementedError` on async methods.

## Where to wire it in Core

- `app/core/config.py:12` `Settings`, and `get_settings()` at line 28: agent mode, max steps, checkpoint path.
- `app/main.py:29-43` `lifespan`: open the checkpointer, build the chat model, compile the graph once.
  `app/main.py:66-73`: pass it to `ActionOrchestrator`.
- `app/core/action_orchestrator.py:136-189` `_run`: replace `propose(...)` (l. 141-147) and the command
  loop (l. 163-189) with `graphe.ainvoke(...)`; l. 173-183 show how a `command.requested` is built and published.
- `app/schemas/simulation.py:84` `ProposalRequest` and `app/api/routes_bus.py:14-32`: `conversation_id`
  on `POST /prompt`, `answer` on `GET /prompts/{id}`.
- `app/core/run_journal.py:34-63`: `answer` field and graph steps.
- `app/simulation/planner.py:78-111`: existing system prompt, a starting point for `prompt.py`.

## Implementation status

The graph is implemented. Differences from the skeleton above: the tools are `lister_pieces`, `lister_appareils`,
`lister_appareils_piece`, `lire_etat_appareil`, `lire_capteurs_piece`, `lire_capacites_appareil` (reads) and `commander` (one ordered batch with
`delay_ms`); nodes are `contexte`, `reflechir`, `agir`, `maison`, `guard` (compiled subgraph), `repondre`; there is no
`confirmation` node yet (`interrupt` is not wired).

The orchestrator always runs the graph. Runnable demo against a local Ollama:
`docs/notebooks/agent-react.ipynb` (`uv pip install -e ".[notebook]"`).

## Who calls the tools (plan mode, `JABFY_PLAN_ACTIF=1`)

The plan (`reflechir`, structured output, no tools) decides the route; most tool calls are then written by the code,
not by the model:

| Plan intention | Route | Who calls a tool |
|---|---|---|
| `commander`, all targets resolved | `trouver` -> `agir` (direct command) -> `guard` | code writes `commander` |
| `lire` (or `lire_etat` targets) | `trouver` -> `lire` -> `lecture` | code calls `lire_etat_appareil` per device |
| `decrire` (rooms, devices of a room, where a device is) | `trouver` -> `agir` <-> `maison` | **the model**, with the read tools only (`commander` is not bound; a `commander` call is treated as off-plan) |
| `preciser`, `hors_maison`, already done | `repondre` | nobody |
| `commander` the code cannot write (non-numeric setting...) | `agir` <-> `maison` / `guard` | the model, all tools |

Fix of 14/12 (bench pass G: `lister_appareils_piece`, `lire_etats` never called): the plan had no intention for a
question about the house itself, so such questions became `hors_maison` or `preciser` and never reached a node where the
model can call a tool; and the final wording step only saw readings of device states, not what the listing tools
returned. Now `decrire` routes to the model with the read tools, and for `decrire` the final wording step receives
the tool results. `attente_ms` is a field of the plan, not a tool: it becomes `delay_ms` in the batch the code writes.
Tests: `tests/agent/test_agent_decrire.py`.
