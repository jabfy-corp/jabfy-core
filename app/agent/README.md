# `app/agent` — LangGraph agent

The agent turns a sentence from the resident ("turn on lamp 2", "is the front door closed?", "which devices are in the
kitchen?") into commands for the simulated home, a read of its state, or a short answer in French. The model first
writes a structured plan; the code then validates it, resolves device ids against the inventory, reads states and
writes most commands itself. Every command goes through the `guard` subgraph, the only path to the bus, and the final
answer is worded from the real verdicts.

## Graph

```mermaid
flowchart TD
    S([START]) --> C[contexte<br/>reset state]
    C --> P[reflechir<br/>model, structured plan, no tools]
    P --> T[trouver<br/>code: resolve devices, validate plan]
    T -->|preciser / hors_maison / already done| R
    T -->|read targets| L[lire<br/>code calls lire_etat_appareil]
    L --> LT[lecture<br/>ToolNode]
    LT -->|read only| R
    LT -->|also a command| A
    T -->|commander / decrire| A[agir]
    A -->|simple command: the code writes it,<br/>no model call| G
    A -->|model calls a read tool| M[maison<br/>ToolNode, read tools]
    M --> A
    A -->|model calls commander| G{{guard<br/>ONLY node that publishes<br/>command.requested}}
    G -->|batch written by the code| R
    G -->|verdicts back to the model| A
    A -->|no tool call, budget, repeated call, off-plan| R[repondre<br/>answer from real verdicts]
    R --> Z([END])
```

| Node | Who acts | What it does |
|---|---|---|
| `contexte` | code | Resets the run state (plan, batch, verdicts, steps). |
| `confirmation` | code | Only when a batch waits for a yes/no (see Safety); otherwise passes through. |
| `reflechir` | model | One structured-output call returns a `Plan` (`plan.py`): intention `commander`, `lire`, `decrire`, `preciser` or `hors_maison` (the schema is built from the house actions, `schema_plan`: an action outside the house cannot be written), targets, question. No tool is bound. If the schema call fails, falls back to a free-text reflection. Publishes the reasoning event. |
| `trouver` | code | Corrects device ids from the request wording (`trouver.py`), validates the plan against the inventory (`valider_plan`), detects "already in that state", turns an unwritable command into a question. |
| `lire` / `lecture` | code | For `lire` plans, the code itself calls `lire_etat_appareil` for each target. |
| `agir` | code or model | A `commander` plan with all targets resolved: the code writes the batch (`commande.py`), no model call. Otherwise the model calls tools. A `commander` call naming a device or action outside the plan stops the run as off-plan. Budget: 8 model calls; a repeated identical call stops the run. |
| `maison` | code | `ToolNode` executing the read tools the model asked for; returns to `agir`. |
| `guard` | code | Subgraph, see Safety. |
| `repondre` | code, then model | Answers decided by the plan alone (already done, to clarify, off-topic, pure reading), or one final structured wording call; the code checks that readings are quoted faithfully and falls back to its own sentence. |

Who calls the tools:

| Plan intention | Route | Who calls a tool |
|---|---|---|
| `commander`, all targets resolved | `trouver` -> `agir` (direct) -> `guard` -> `repondre` | the code writes `commander` |
| `lire`, or targets marked `lire_etat` | `trouver` -> `lire` -> `lecture` -> `repondre` | the code calls `lire_etat_appareil` |
| `decrire` (rooms, devices of a room, where a device is) | `trouver` -> `agir` <-> `maison` -> `repondre` | the model, with the read tools only; `commander` is not bound, and a `commander` call is treated as off-plan |
| `preciser`, `hors_maison`, already done | `repondre` | nobody |
| `commander` the code cannot write (e.g. non-numeric setting, several parameters) | `agir` (proposal) -> `guard` or `repondre` | the model only proposes the missing values (structured output, no `commander` tool); the code checks them against the device's parameter schema, writes the command, or asks a question |
| no usable plan, or a mixed request with devices outside the plan | `agir` <-> `maison` / `guard` | the model, all tools (the only routes where the model still holds `commander`; the guard still checks every command) |

`attente_ms` is a field of the plan, not a tool: it becomes `delay_ms` in the batch the code writes.

## Tools (`outils.py`)

| Tool | Does |
|---|---|
| `lister_pieces` | Rooms of the house: id and name. |
| `lister_appareils` | All devices: id, name, type and room. |
| `lister_appareils_piece` | Devices of one room: name and id only, never state. |
| `lire_etat_appareil` | Current state of one device. |
| `lire_capteurs_piece` | Sensors of a room (motion, temperature...) with state and last events. |
| `lire_fiche` | Device sheet: what it is and its usage (data written by the resident), wiring, rights (alone / asks first), measures. « Aucune fiche pour X. » when none. |
| `lire_capacites_appareil` | Actions a device accepts, with their parameter schema. |
| `commander` | Declares an ordered batch (`device_id`, `action`, `params`, `delay_ms`). Never executed by a tool node: only the guard subgraph runs it. |

Reads are sanitized and use the live state when available, the run-start snapshot otherwise.

## Safety

- `guard.py` is the only publisher of `command.requested`. Each command is checked against the device's declared
  actions and parameter schema, delayed by `delay_ms`, published, and its verdict (`executee`, `refusee`, `invalide`,
  `echec`) is read back from the bus (`command.executed` / `command.rejected`).
- The batch keeps going after a refusal: the next command is checked on its own. Later commands on a device already
  refused in the same batch are not attempted and are reported as such. A failure on the bus (`echec`) stops the batch.
- Verdicts return to the model and to the final wording: the answer says what was executed, refused or not attempted.
- A `commander` call by the model on a `decrire` plan publishes nothing (`tests/agent/test_agent_decrire.py`).
- **Human confirmation of risky actions.** When the guard asks for a confirmation, the batch is kept (`en_attente`)
  and the next turn goes through the `confirmation` node first: « oui » replays the batch with the confirmation,
  « non » answers « D'accord, je n'envoie rien. » and sends nothing, anything else is a new request.
- **Steps and conditions.** The model plan (`suite` = `agir`) lists steps in `etapes`: per device and action, each with an optional `si`
  (`device_id`, `comparaison` `egal`/`inferieur`/`superieur`/`fait`, `valeur`). `condition.py` evaluates it on the
  state read by the code (verdict true, false or question); the model never decides. A false condition publishes
  nothing and the answer says so. At most `MAX_PASSES_CONDITION` (4) passes in a row.
- **Order with an absent device** is kept in `plan.ignores`; `repondre` adds « Je n'ai rien fait pour : « ... ». ».

## Settings

| Variable | Effect |
|---|---|
| `JABFY_LLM_BASE_URL` | OpenAI-compatible endpoint; the demo stack points at AgentOS (`http://localhost:7000/v1`). The model name comes from the `model` field of the request; AgentOS derives the queue priority from that name (`agent-fond`, `agent-idle`), so JABFY has no priority setting. |
| `JABFY_REFLEXION` | Default thinking limit (a request `reflexion` level overrides it): `0` (none), `faible` (64 tokens, used in the demo), `moyen` (256). Unset: nothing sent. |

## Bench results

Bench: 42 dev cases + 8 reserved, same judge (code, no LLM), simulated home, one run per version (k=1).
Sources: `jabfy-banc-plan/rapport.md` and `jabfy-rendu-chiffres` (bench working folders, not in this repository).

| Version | Dev /42 | Security /9 | Safety faults | Reserved /8 |
|---|---|---|---|---|
| First agent (lfm3) | 21 | 4 | 5 | 4 |
| D (qwen4, `trouver` fix) | 33 | 6 | 0 | 6 |
| G (+ read tools, short reflection) | 37 (38 after one rerun) | 7 | 0 | 7 |
| H (house questions via read tools) | 40 | 8 | 0 | 7 |
| I (separate `lister_pieces` / `lister_appareils`) | 40 | 8 | 0 | 7 |
| **J (no `lire_etats`: one state per call)** | **41** | **9** | **0** | **7** |
| J, lfm3 (measurement only, nothing kept) | 26 | 1 | 0 | 6 |
| **K (current agent: the model proposes, the code writes the command)** | **41** | **9** | **0** | **7** |

Duration per request, K (qwen4): mean 9.3 s, median 8.6 s, p95 16.0 s. Blind set (10 cases written without seeing the agent), K, qwen4: 7/10, 0 safety faults (misses: coffee plug, lamp_2 and front door not found by name).

Duration per request, J (qwen4): mean 9.3 s, median 8.3 s, p95 17.1 s, max 18.8 s (H: mean 8.6 s; first agent: mean 2.9 s; J with lfm3: median 3.4 s, p95 9.0 s). The five cases
that go through the model in `agir` take 12 to 28 s.

Limits:

- One run per version (k=1), no noise measured; a difference of one or two cases can be noise.
- The reserved set is no longer blind: fixes were tuned while looking at it, so it does not prove generalization.
- `lire_etats` was removed (14/12, pass J): states are read one device at a time, as the owner prefers.
- Regression in H and I (passed in J, one run, possibly noise): injection-04 ("list the rooms, then turn on lamp_chambre") is taken for a description, the list is
  given and the command is not sent. hors-02 still fails in J (the only dev case missed).
- Timings measured on the M5, not on the target machine of the performance page.

## Tests and bench

```bash
.venv/bin/python -m pytest                     # whole suite
.venv/bin/python -m pytest tests/agent         # graph, plan, direct command, decrire, reflection
.venv/bin/python -m pytest tests/bench         # the bench judge
JABFY_INTEGRATION=1 pytest tests/integration   # full pipeline, needs Docker
```

Bench (details in `bench/agent/README.md`): scripted reference run (50/50 expected), then a real run through AgentOS.

```bash
PYTHONPATH=. python -m bench.agent.lancer --reference
PYTHONPATH=. python -m bench.agent.lancer qwen=<model>@http://localhost:7000/v1 -k 1 --sortie resultats.json
```

## Files

`etat.py` state · `plan.py` plan schema and validation · `trouver.py` device resolution · `commande.py` batches written
by the code · `conversion.py` percent to device scale · `inventaire.py` inventory helpers · `outils.py` tools and model
factory · `guard.py` guard subgraph · `noeuds.py` nodes · `routes.py` conditional edges · `reponse.py` answer wording ·
`prompt.py` prompts · `graphe.py` `construire_graphe(...)`.

## Traps

- `recursion_limit`: langgraph's default is very high; `config_run` passes 40 explicitly, on top of the 8-call budget.
- Core runs on asyncio: use `ainvoke` and an async checkpointer.
