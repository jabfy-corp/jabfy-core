# Fonctionnement interne

## Parcours d'une demande

```mermaid
sequenceDiagram
    participant C as Client
    participant R as routes_bus
    participant B as Bus (jabfy-bus)
    participant O as ActionOrchestrator
    participant S as jabfy-simulation
    participant L as Serveur LLM
    participant G as CoreGuard (jabfy-guard)
    participant E as ExecutionLayer
    C->>R: POST /prompt
    R->>B: user_situation
    R-->>C: 202 {prompt_id}
    B->>O: user_situation
    O->>S: GET /api/ai/context
    S-->>O: maison, appareils, capacités
    O->>L: proposition (JSON Schema)
    L-->>O: explication + commandes
    O->>B: automation.core_reasoning
    loop chaque commande, après son delay_ms
        O->>B: command.requested
        B->>G: autorisation
        alt refusée
            G-->>B: rejected
            B-->>O: arrêt de l'exécution
        else acceptée
            G-->>B: approved
            B->>E: envoi MQTT <topic>/set
            E-->>B: command.executed
        end
    end
    C->>R: GET /prompts/{id}
```

Une exécution démarre aussi sans client : si `JABFY_HEADLESS_MODEL` est défini, un changement de valeur sur une entité `binary_sensor` (mouvement, contact de porte, fuite…) publie une situation nettoyée sur le bus. Chaque capteur a un délai minimal entre deux déclenchements (`JABFY_HEADLESS_COOLDOWN_SECONDS`).

## Modules

| Module | Rôle |
|---|---|
| `app/main.py` | Crée l'application FastAPI, le CORS, le bus, l'orchestrateur ; monte les routes HTTP et WebSocket |
| `app/api/routes_bus.py` | `/prompt`, `/prompts/{id}`, `/state`, `/audit/verify` |
| `app/api/routes_simulation.py` | `/simulation/home`, `/simulation/propose` |
| `app/api/routes_health.py`, `routes_models.py` | `/health`, `/models` |
| `app/core/bus_runtime.py` | `BusRuntime` : bus, journal d'audit, registre des entités, adaptateur Zigbee2MQTT, moteur de vérification, couche d'exécution |
| `app/core/action_orchestrator.py` | Participant du bus : transforme une situation en appel au modèle, puis publie les commandes une à une |
| `app/core/guard.py` | `CoreGuard` : construit les règles jabfy-guard à partir de `config/bus.json` et de l'inventaire, autorise chaque commande |
| `app/core/run_journal.py` | Garde les 100 dernières exécutions et l'état de chaque étape |
| `app/core/sanitize.py` | Nettoie toute chaîne externe avant qu'elle n'atteigne le modèle |
| `app/core/llm_client.py`, `openai_client.py` | Interface `LLMClient` et implémentation OpenAI-compatible (`httpx`) |
| `app/simulation/client.py`, `planner.py` | Lecture de l'inventaire du simulateur et construction de la proposition |
| `app/schemas/` | Contrats d'API et d'inventaire (pydantic) |
| `config/bus.json` | Politiques de vérification |

Le détail de chaque fichier est dans la [documentation du code](code/README.md).

## Statuts

| Statut d'exécution | Sens |
|---|---|
| `queued` | En attente du worker |
| `planning` | Inventaire et appel au modèle en cours |
| `running` | Commandes en cours de publication |
| `completed` | Toutes les commandes ont été exécutées |
| `no_action` | Le modèle n'a proposé aucune commande |
| `rejected` | La vérification a refusé une commande |
| `failed` | Erreur du simulateur, du modèle, du transport ou interne (voir `error`) |

Statuts d'étape : `pending`, `requested`, `approved`, `rejected`, `executed`, `failed`.

## Choix d'implémentation

- **La vérification est une barrière stricte.** Toute commande passe par le `VerificationEngine` de jabfy-bus, qui délègue la décision à `CoreGuard`. Une commande dont la source, l'entité ou le topic sort de l'inventaire est refusée (`guard:UNTRUSTED_TARGET`). Ne pas ajouter de chemin qui contourne cette étape.
- **Refus par défaut.** Seules les politiques de `config/bus.json` autorisent quelque chose : `core_lights_v1` (lumières et interrupteurs) et `core_thermostat_v1` (thermostat). Volets, climatisation, serrures… sont refusés.
- **Valeur écrite avec son unité.** `valider_plan` lit « 50 % » ou « 21 °C » comme le nombre quand l'unité est déjà dans `unite` du plan ; sinon `construire_lot` ne savait pas lire la valeur et redemandait « Quelle valeur voulez-vous … ? » alors qu'elle avait été dite (page vocale, 14/12).
- **Conversation sur plusieurs tours.** Un `conversation_id` envoyé avec `POST /prompt` devient le `thread_id` du checkpointer : le tour suivant reçoit les messages précédents. Chaque tour repart d'un état propre (étapes, verdicts, lot, refus) ; seuls la question posée au tour d'avant et les appareils sur lesquels le fil s'est arrêté (`appareils_du_fil` : les cibles du dernier tour qui en avait) sont gardés. Quand les mots du tour désignent plusieurs appareils (« la lampe ») et qu'un seul d'entre eux est dans `appareils_du_fil`, c'est celui-là (report de contexte, *slot carryover*) ; sans tour précédent, la question « Quel appareil voulez-vous dire ? » reste posée. Une réponse qui ne nomme aucun appareil (« oui ») est lue avec cette question pour trouver l'appareil ; si le code ne peut pas trancher avec la question (aucun appareil, ou plusieurs : la question nomme aussi ce qui manque et d'autres capteurs), le plan du modèle est gardé, contrôlé par `valider_plan`, au lieu de redemander « Quel appareil voulez-vous dire ? ». Le fil vit en mémoire : un redémarrage du core l'efface.
- **Niveau de réflexion et pensée.** `reflexion` (`aucune`, `faible`, `moyenne`, `elevee`) est choisi par message et relayé jusqu'à l'appel du modèle (`extra_body`) ; il l'emporte sur `JABFY_REFLEXION`, qui reste le défaut quand le champ est absent. Le modèle est une sous-classe de `ChatOpenAI` (`app/agent/raisonnement.py`) en flux : elle rend le `reasoning_content` de llama.cpp que langchain_openai ignore, et l'orchestrateur le publie en évènements `pensee` (noeud, texte).
- **Appareil introuvable : la question du modèle d'abord.** Quand le code ne trouve pas un appareil nommé (« la temp de la cuisine » sans capteur en cuisine), la réponse pose la question que le modèle a écrite dans son plan (« Veux-tu que je lise celui du salon ? ») ; « Pouvez-vous reformuler ? » ne vient que si le modèle n'en a pas.
- **Une exécution à la fois.** Les exécutions passent par une file bornée (16 tâches) lue par un seul worker. File pleine : `POST /prompt` répond 429.
- **Arrêt au premier refus.** L'orchestrateur s'arrête à la première commande refusée ou en échec ; les suivantes ne sont pas publiées.
- **Séquences temporisées.** Une commande peut porter `delay_ms` (0 à 10 000). Une proposition contient au plus 60 commandes et la somme des délais ne dépasse pas 60 secondes.
- **Les entrées externes sont nettoyées, mais ce n'est pas la garantie.** Noms d'appareils, pièces, états et situations de capteurs sont débarrassés des caractères de contrôle, des marqueurs de gabarit de chat et des blocs Markdown, puis tronqués (200 caractères par champ, 4 000 par message). La garantie reste la vérification.
- **Sortie structurée.** Le modèle reçoit le JSON Schema de la proposition dans `response_format`, avec une température de zéro. La proposition entière est ensuite contrôlée contre les capacités et les schémas de paramètres des appareils : une commande invalide rejette toute la proposition.
- **Inventaire tolérant aux pannes.** Au démarrage, jabfy-core tente d'enregistrer l'inventaire du simulateur ; en cas d'échec il le signale et réessaie à chaque exécution.
- **Le client LLM est remplaçable.** `LLMClient` est un `Protocol`, le backend se choisit avec `JABFY_LLM_PROVIDER`, et le transport `httpx` est injectable pour les tests. Certains serveurs (llama.cpp) renvoient HTTP 200 avec un corps `{"error": …}` : c'est traité comme une erreur.
