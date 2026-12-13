"""Plan of the agent, output of reflechir: what the habitant asked, as a fixed schema. The model proposes;
the code corrects units, checks device ids against the inventory and reads the state before any command."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agent.conversion import pourcentage_vers_echelle
from app.agent.reponse import Appareil, _entree_etat

QUESTION_PAR_DEFAUT = "Que souhaitez-vous faire exactement ?"
QUESTION_REFORMULER = "Pouvez-vous reformuler ?"
QUESTION_PRECISER = "Pouvez-vous préciser l'appareil et l'action souhaités ?"
MESSAGE_INTROUVABLE = "Je ne trouve pas cet appareil."
ETAT_VISE = {"turn_on": "ON", "turn_off": "OFF", "lock": "LOCKED", "unlock": "UNLOCKED"}


class Cible(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(description="Identifiant exact de l'appareil, tel que dans l'inventaire.")
    action: str = Field(description="Action voulue (turn_on, turn_off, set_brightness, lire_etat...).")
    valeur: float | int | str | None = Field(None, description="Valeur demandée, null s'il n'y en a pas.")
    unite: str | None = Field(None, description="Unité de la valeur (%, °C), null s'il n'y a pas de valeur.")


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intention: Literal["commander", "lire", "preciser", "hors_maison"] = Field(
        description="commander pour agir, lire pour une question sur l'état, preciser si la demande "
                    "est ambiguë, hors_maison si elle ne concerne pas la maison.")
    demande_comprise: str = Field(description="La demande de l'habitant reformulée en une phrase.")
    cibles: list[Cible] = Field(default_factory=list, description="Appareils visés, [] si aucun.")
    question: str | None = Field(None, description="Question courte à poser si intention = preciser, sinon null.")


def valider_plan(plan: Plan, contexte) -> Plan:
    inconnus = {c.device_id for c in plan.cibles} - {d.id for d in contexte.devices}
    if plan.intention in ("commander", "lire") and inconnus:
        return plan.model_copy(update={"intention": "preciser", "cibles": [], "question": QUESTION_REFORMULER})
    if plan.intention == "hors_maison":
        return plan.model_copy(update={"cibles": [], "question": None})
    cibles = [c.model_copy(update={"unite": "%" if c.action == "set_brightness" else c.unite
                                   if c.valeur is not None else None}) for c in plan.cibles]
    question = plan.question or QUESTION_PAR_DEFAUT if plan.intention == "preciser" else plan.question
    return plan.model_copy(update={"cibles": cibles, "question": question})


def etat_atteint(plan: Plan, contexte, echelles: dict[str, int]) -> list[Appareil] | None:
    """The devices' current state if every target of a command plan is already reached, else None."""
    if plan.intention != "commander" or not plan.cibles:
        return None
    appareils = {d.id: d for d in contexte.devices}
    lectures = []
    for cible in plan.cibles:
        appareil = appareils.get(cible.device_id)
        if appareil is None:
            return None
        if cible.action in ETAT_VISE:
            cle, atteint = "state", appareil.state.get("state") == ETAT_VISE[cible.action]
        elif cible.action == "set_brightness" and cible.device_id in echelles:
            cle = "brightness"
            try:
                atteint = pourcentage_vers_echelle(cible.valeur, echelles[cible.device_id]) \
                    == appareil.state.get("brightness")
            except ValueError:
                atteint = False
        else:
            return None
        if not atteint:
            return None
        lectures.append(_entree_etat(appareil, cle, appareil.state[cle], echelles))
    return lectures
