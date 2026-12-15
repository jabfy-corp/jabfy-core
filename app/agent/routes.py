"""Routing functions used by the conditional edges."""
from typing import Literal

from app.agent.etat import MessagesState
from app.agent.plan import Plan, cibles_lecture, lecture_seule


def apres_agir(state: MessagesState) -> Literal["maison", "guard", "repondre"]:
    if state.get("statut"):
        return "repondre"
    appels = state["messages"][-1].tool_calls
    if not appels:
        return "repondre"
    if any(appel["name"] == "commander" for appel in appels):
        return "guard"
    return "maison"


def apres_trouver(state: MessagesState) -> Literal["lire", "agir", "repondre"]:
    plan = state.get("plan")
    if state.get("deja_fait") or (plan and plan["intention"] in ("preciser", "hors_maison")):
        return "repondre"
    if plan and cibles_lecture(Plan.model_validate(plan)):
        return "lire"
    return "agir"


def apres_lecture(state: MessagesState) -> Literal["agir", "repondre"]:
    return "repondre" if lecture_seule(Plan.model_validate(state["plan"])) else "agir"


def apres_guard(state: MessagesState) -> Literal["agir", "repondre"]:
    if state.get("suite_conditionnee") and not state.get("en_attente"):
        return "agir"
    return "repondre" if state.get("direct") or state.get("en_attente") else "agir"


def apres_confirmation(state: MessagesState) -> Literal["reflechir", "guard", "__end__"]:
    if state.get("direct"):
        return "guard"
    return "__end__" if state.get("statut") else "reflechir"
