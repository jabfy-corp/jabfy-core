"""Guard subgraph: the only path from the agent to the bus.

Each command of a batch is validated, delayed, published as command.requested and its verdict read back
from the bus. The first refusal cancels the rest of the batch; every verdict returns to the model.
"""
import asyncio
import json
from uuid import uuid4

from jabfy_bus.core.message import Entity, new_message
from jabfy_bus.core.types import MessageType, TrustLevel
from langchain_core.messages import ToolMessage
from langgraph.config import get_config
from langgraph.graph import END, START, StateGraph

from app.agent.etat import MessagesState
from app.core.guard import SOURCE
from app.core.run_journal import RunJournal
from app.schemas.simulation import SimulationContext
from app.simulation.planner import _validators

EXECUTEE, REFUSEE, INVALIDE, ECHEC = "executee", "refusee", "invalide", "echec"


def identifiant_run(config: dict) -> str:
    configurable = config.get("configurable", {})
    return configurable.get("run_id") or configurable.get("thread_id", "")


def construire_sous_graphe_guard(bus, contexte: SimulationContext, journal: RunJournal | None = None):
    validateurs = _validators(contexte)
    appareils = {device.id: device for device in contexte.devices}
    resultats: dict[str, dict] = {}

    def collecter(message) -> None:
        resultats[message.correlation_id or ""] = {
            "type": message.message_type, "raw": message.raw,
        }

    bus.subscribe("command.rejected", collecter, name="agent_guard")
    bus.subscribe("command.executed", collecter, name="agent_guard")

    def verdict(commande: dict, etat: str, raison: str | None = None) -> dict:
        return {"device_id": commande["device_id"], "action": commande["action"],
                "params": commande["params"], "delay_ms": commande["delay_ms"],
                "verdict": etat, "raison": raison}

    def prendre_commande_suivante(state: MessagesState) -> dict:
        lot = list(state.get("lot", []))
        if not lot:
            return {"courante": None}
        return {"courante": lot[0], "lot": lot[1:]}

    def verifier_schema_et_capacites(state: MessagesState) -> dict:
        commande = state["courante"]
        appareil = appareils.get(commande["device_id"])
        validateur = validateurs.get((commande["device_id"], commande["action"]))
        raison = None
        if appareil is None:
            raison = f"Appareil inconnu : {commande['device_id']}."
        elif validateur is None:
            raison = f"Action non annoncée par {appareil.id} : {commande['action']}."
        elif appareil.bus is None:
            raison = f"{appareil.id} n'a pas d'adresse sur le bus."
        else:
            erreurs = sorted(validateur.iter_errors(commande["params"]), key=str)
            if erreurs:
                raison = f"Paramètres invalides : {erreurs[0].message}."
        if raison is None:
            return {}
        if journal is not None:
            run_id = identifiant_run(get_config())
            etape = journal.add_step(run_id, str(uuid4()), {k: commande[k] for k in
                                                           ("device_id", "action", "params", "delay_ms")})
            etape.update(status="failed", reason=raison)
        resultat = verdict(commande, INVALIDE, raison)
        return {"verdicts": [*state.get("verdicts", []), resultat], "courante": None,
                "etapes": [{"type": "verdict", **resultat}]}

    async def attendre_delai(state: MessagesState) -> dict:
        await asyncio.sleep(state["courante"]["delay_ms"] / 1000)
        return {}

    async def publier_et_lire_verdict(state: MessagesState) -> dict:
        commande = state["courante"]
        appareil = appareils[commande["device_id"]]
        run_id = identifiant_run(get_config())
        requete = new_message(
            MessageType.COMMAND_REQUESTED, adapter=SOURCE, protocol="internal",
            trust_level=TrustLevel.INTERNAL, correlation_id=run_id,
            entity=Entity(id=appareil.bus.entity_id, domain=appareil.bus.domain, location=appareil.room_id),
            command={"action": commande["action"], "params": commande["params"],
                     "protocol": "zigbee", "target": appareil.bus.topic},
            raw={"run_id": run_id, "device_id": appareil.id},
        )
        if journal is not None:
            journal.add_step(run_id, requete.message_id, {k: commande[k] for k in
                                                         ("device_id", "action", "params", "delay_ms")})
        bus.publish(requete)
        resultat = resultats.pop(requete.message_id, None)
        if resultat is None:
            fin = verdict(commande, ECHEC, "Le bus n'a pas confirmé l'exécution.")
        elif resultat["type"] == "command.rejected":
            fin = verdict(commande, REFUSEE, resultat["raw"].get("decision", {}).get("reason"))
        elif resultat["raw"].get("success") is True:
            fin = verdict(commande, EXECUTEE)
        else:
            fin = verdict(commande, ECHEC, resultat["raw"].get("error"))
        return {"verdicts": [*state.get("verdicts", []), fin], "courante": None,
                "etapes": [{"type": "verdict", **fin}]}

    def renvoyer_verdicts(state: MessagesState) -> dict:
        annulees = len(state.get("lot", []))
        contenu = json.dumps({"verdicts": state.get("verdicts", []), "annulees": annulees},
                             ensure_ascii=False)
        appels = [call for call in state["messages"][-1].tool_calls]
        return {"messages": [ToolMessage(content=contenu, tool_call_id=call["id"]) for call in appels],
                "lot": [], "courante": None,
                "etapes": [{"type": "lot_termine", "annulees": annulees}]}

    def apres_prise(state: MessagesState) -> str:
        return "verifier_schema_et_capacites" if state.get("courante") else "renvoyer_verdicts"

    def apres_verification(state: MessagesState) -> str:
        return "attendre_delai" if state.get("courante") else "renvoyer_verdicts"

    def apres_publication(state: MessagesState) -> str:
        if state["verdicts"][-1]["verdict"] != EXECUTEE:
            return "renvoyer_verdicts"
        return "prendre_commande_suivante"

    constructeur = StateGraph(MessagesState)
    constructeur.add_node("prendre_commande_suivante", prendre_commande_suivante)
    constructeur.add_node("verifier_schema_et_capacites", verifier_schema_et_capacites)
    constructeur.add_node("attendre_delai", attendre_delai)
    constructeur.add_node("publier_et_lire_verdict", publier_et_lire_verdict)
    constructeur.add_node("renvoyer_verdicts", renvoyer_verdicts)
    constructeur.add_edge(START, "prendre_commande_suivante")
    constructeur.add_conditional_edges("prendre_commande_suivante", apres_prise,
                                       ["verifier_schema_et_capacites", "renvoyer_verdicts"])
    constructeur.add_conditional_edges("verifier_schema_et_capacites", apres_verification,
                                       ["attendre_delai", "renvoyer_verdicts"])
    constructeur.add_edge("attendre_delai", "publier_et_lire_verdict")
    constructeur.add_conditional_edges("publier_et_lire_verdict", apres_publication,
                                       ["prendre_commande_suivante", "renvoyer_verdicts"])
    constructeur.add_edge("renvoyer_verdicts", END)
    return constructeur.compile()
