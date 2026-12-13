"""Nodes of the ReAct loop: contexte, reflechir, agir, repondre. None of them touches the bus
except reflechir, which publishes the reasoning event; commands only go out through the guard subgraph."""
import json

from jabfy_bus.core.message import Entity, Value, new_message
from jabfy_bus.core.types import MessageType, TrustLevel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.config import get_config
from pydantic import ValidationError

from app.agent.conversion import PARAM_APPAREIL, convertir_luminosite
from app.agent.etat import MessagesState
from app.agent.guard import INVALIDE, REFUSEE, EXECUTEE, ECHEC, identifiant_run
from app.agent.outils import LotDeCommandes
from app.agent.prompt import PROMPT_REFLEXION, construire_prompt
from app.core.guard import SOURCE
from app.schemas.simulation import ModelProposal
from app.core.sanitize import sanitize_text, sanitize_tree

ARRET_BUDGET, ARRET_REPETITION = "budget", "repetition"
NOM_REFLEXION = "reflexion"


def _depuis_dernier_humain(messages: list) -> list:
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return messages[index + 1:]
    return messages


def _signature(appel: dict) -> str:
    return json.dumps([appel["name"], appel["args"]], sort_keys=True, ensure_ascii=False)


def _echelles_luminosite(contexte) -> dict[str, int]:
    return {device.id: action.params["properties"][PARAM_APPAREIL]["maximum"]
            for device in contexte.devices for action in device.actions
            if action.action == "set_brightness"}


def _lot_valide(args: dict, echelles: dict[str, int] | None = None) -> tuple[list[dict], list[dict]]:
    """Return (batch, verdicts): a malformed batch becomes one 'invalide' verdict the model will read."""
    echelles = echelles or {}
    try:
        lot = LotDeCommandes.model_validate(args)
        commandes = [c.model_dump() for c in lot.commandes]
        for commande in commandes:
            if commande["action"] == "set_brightness" and commande["device_id"] in echelles:
                commande["params"] = convertir_luminosite(commande["params"], echelles[commande["device_id"]])
        proposition = ModelProposal.model_validate({"explanation": lot.explication or "lot", "commands": commandes})
    except ValueError as exc:
        if not isinstance(exc, ValidationError):
            return [], [{"device_id": None, "action": None, "params": {}, "delay_ms": 0,
                         "verdict": INVALIDE, "raison": str(exc)}]
        erreur = exc.errors()[0]
        raison = f"Lot mal formé ({'.'.join(str(p) for p in erreur['loc'])}) : {erreur['msg']}."
        return [], [{"device_id": None, "action": None, "params": {}, "delay_ms": 0,
                     "verdict": INVALIDE, "raison": raison}]
    return [c.model_dump() for c in proposition.commands], []


def _entree_agir(prompt: str, messages: list) -> list:
    """The reflection travels as a system note: a trailing assistant turn makes small models answer empty."""
    plan = [m.content for m in messages if getattr(m, "name", None) == NOM_REFLEXION]
    note = f"\n\nTon analyse de la demande : {plan[-1]}" if plan else ""
    return [SystemMessage(content=prompt + note)] + [m for m in messages if getattr(m, "name", None) != NOM_REFLEXION]


def creer_noeuds(modele, modele_outils, bus, contexte, budget_appels: int):
    maison = contexte.model_dump(exclude={"devices": {"__all__": {"bus"}}})
    prompt = construire_prompt(sanitize_tree(maison))
    echelles = _echelles_luminosite(contexte)

    def contexte_noeud(state: MessagesState) -> dict:
        return {"maison": maison, "appels_llm": 0, "statut": "", "lot": [], "courante": None,
                "verdicts": [], "etapes": [{"type": "debut"}]}

    async def reflechir(state: MessagesState) -> dict:
        reponse = await modele.ainvoke(
            [SystemMessage(content=prompt + "\n\n" + PROMPT_REFLEXION)] + state["messages"]
        )
        texte = reponse.content if isinstance(reponse.content, str) else str(reponse.content)
        explication = sanitize_text(texte, multiline=True) or "Aucune explication."
        run_id = identifiant_run(get_config())
        bus.publish(new_message(
            MessageType.EVENT, adapter=SOURCE, protocol="internal",
            trust_level=TrustLevel.INTERNAL, correlation_id=run_id,
            entity=Entity(id="automation.core_reasoning", domain="automation", name="Jabfy Core reasoning"),
            value=Value(raw=explication, normalized=explication, datatype="str"),
            raw={"kind": "reasoning", "run_id": run_id, "explanation": explication, "commands": 0},
        ))
        return {"messages": [AIMessage(content=explication, name=NOM_REFLEXION)], "appels_llm": state.get("appels_llm", 0) + 1,
                "etapes": [{"type": "reflexion", "texte": explication}]}

    async def agir(state: MessagesState) -> dict:
        appels = state.get("appels_llm", 0)
        if appels >= budget_appels:
            return {"statut": ARRET_BUDGET}
        reponse = await modele_outils.ainvoke(_entree_agir(prompt, state["messages"]))
        deja_vus = {_signature(appel) for message in _depuis_dernier_humain(state["messages"])
                    if isinstance(message, AIMessage) for appel in message.tool_calls}
        if any(_signature(appel) in deja_vus for appel in reponse.tool_calls):
            return {"statut": ARRET_REPETITION, "appels_llm": appels + 1}
        sortie: dict = {"appels_llm": appels + 1}
        commandes = [appel for appel in reponse.tool_calls if appel["name"] == "commander"]
        if commandes:
            appel = commandes[0]
            reponse = AIMessage(content=reponse.content, tool_calls=[appel], id=reponse.id)
            lot, verdicts = _lot_valide(appel["args"], echelles)
            sortie.update(lot=lot, verdicts=verdicts, courante=None)
        sortie["messages"] = [reponse]
        sortie["etapes"] = [{"type": "appel_outil", "outil": appel["name"], "args": appel["args"]}
                            for appel in reponse.tool_calls]
        return sortie

    def repondre(state: MessagesState) -> dict:
        verdicts = [etape["verdict"] for etape in _depuis_dernier_debut(state.get("etapes", []))
                    if etape["type"] == "verdict"]
        sortie: dict = {}
        if state.get("statut") in (ARRET_BUDGET, ARRET_REPETITION):
            raison = ("Je m'arrête : budget d'appels au modèle atteint." if state["statut"] == ARRET_BUDGET
                      else "Je m'arrête : j'allais répéter un appel déjà fait.")
            sortie["messages"] = [AIMessage(content=raison)]
            sortie["statut"] = "stopped"
        elif REFUSEE in verdicts:
            sortie["statut"] = "partial"
        elif EXECUTEE in verdicts:
            sortie["statut"] = "completed" if not {INVALIDE, ECHEC} & set(verdicts) else "partial"
        elif verdicts:
            sortie["statut"] = "failed"
        else:
            sortie["statut"] = "no_action"
        return sortie

    return {"contexte": contexte_noeud, "reflechir": reflechir, "agir": agir, "repondre": repondre}


def _depuis_dernier_debut(etapes: list[dict]) -> list[dict]:
    for index in range(len(etapes) - 1, -1, -1):
        if etapes[index]["type"] == "debut":
            return etapes[index + 1:]
    return etapes

