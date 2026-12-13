"""Routing functions used by the conditional edges."""
from typing import Literal

from app.agent.etat import MessagesState


def apres_agir(state: MessagesState) -> Literal["maison", "guard", "repondre"]:
    if state.get("statut"):
        return "repondre"
    appels = state["messages"][-1].tool_calls
    if not appels:
        return "repondre"
    if any(appel["name"] == "commander" for appel in appels):
        return "guard"
    return "maison"


def apres_reflechir(state: MessagesState) -> Literal["agir", "repondre"]:
    plan = state.get("plan")
    if state.get("deja_fait") or (plan and plan["intention"] in ("preciser", "hors_maison")):
        return "repondre"
    return "agir"
