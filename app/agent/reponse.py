"""Final answer of the agent: a fixed schema. The model only writes `message` and `question`;
statut, devices, values and units come from the guard verdicts and the inventory snapshot."""
import json
import re
from typing import Any, Literal

from langchain_core.messages import AIMessage, ToolMessage
from pydantic import BaseModel, ConfigDict, Field

from app.agent.conversion import PARAM_APPAREIL

LU = "lu"
UNITES = {"temperature": "°C", "local_temperature": "°C", "occupied_heating_setpoint": "°C",
          "humidity": "%", "battery": "%", "brightness": "%"}
GRANDEURS = {"temperature": "température", "local_temperature": "température",
             "occupied_heating_setpoint": "consigne", "humidity": "humidité", "battery": "batterie",
             "brightness": "luminosité"}
ETATS = {"ON": "allumé", "OFF": "éteint", "LOCKED": "verrouillé", "UNLOCKED": "déverrouillé",
         "OPEN": "ouvert", "CLOSED": "fermé"}
STATUTS_CODE = {"completed": "fait", "partial": "refuse", "failed": "refuse", "no_action": "info",
                "stopped": "incompris"}


def unite_de(cle: str) -> str | None:
    return UNITES.get(cle)


class SortieModele(BaseModel):
    """What the model is asked to produce: nothing the code can know better."""
    model_config = ConfigDict(extra="forbid")

    message: str = Field(description="Une ou deux phrases en français pour l'habitant. "
                                     "Cite chaque valeur avec son unité, comme dans les faits.")
    question: str | None = Field(None, description="Question courte si la demande est ambiguë, sinon null.")


class Appareil(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: str
    nom: str
    action: str
    grandeur: str | None = None
    valeur: float | int | str | None = None
    unite: str | None = None
    valeur_appareil: float | int | str | None = None
    echelle_appareil: str | None = None
    resultat: Literal["executee", "refusee", "invalide", "echec", "lu"]
    raison: str | None = None


class ReponseAgent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statut: Literal["fait", "deja_fait", "refuse", "info", "question", "incompris", "hors_maison"]
    message: str
    appareils: list[Appareil] = Field(default_factory=list)
    question: str | None = None


def _nombre(valeur: Any) -> bool:
    return isinstance(valeur, (int, float)) and not isinstance(valeur, bool)


def _formater(valeur: Any) -> str:
    return str(int(valeur)) if isinstance(valeur, float) and valeur.is_integer() else str(valeur)


def _entree_etat(appareil, cle: str, brut: Any, echelles: dict[str, int]) -> Appareil | None:
    if cle == "state":
        return Appareil(device_id=appareil.id, nom=appareil.name, action="lire_etat", grandeur="état",
                        valeur=ETATS.get(str(brut), str(brut)), valeur_appareil=str(brut), resultat=LU)
    if cle not in UNITES or not _nombre(brut):
        return None
    valeur, echelle = brut, None
    if cle == "brightness" and appareil.id in echelles and echelles[appareil.id]:
        valeur = round(brut * 100 / echelles[appareil.id])
        echelle = f"0-{echelles[appareil.id]}"
    return Appareil(device_id=appareil.id, nom=appareil.name, action="lire_etat", grandeur=GRANDEURS[cle],
                    valeur=valeur, unite=UNITES[cle], valeur_appareil=brut, echelle_appareil=echelle,
                    resultat=LU)


def _lectures(messages: list, appareils: dict, echelles: dict[str, int]) -> list[Appareil]:
    sorties = []
    for message in messages:
        if not isinstance(message, ToolMessage):
            continue
        try:
            donnees = json.loads(message.content)
        except (TypeError, ValueError):
            continue
        for fiche in donnees if isinstance(donnees, list) else [donnees]:
            if not isinstance(fiche, dict) or not isinstance(fiche.get("etat"), dict) \
                    or fiche.get("id") not in appareils:
                continue
            for cle, brut in fiche["etat"].items():
                entree = _entree_etat(appareils[fiche["id"]], cle, brut, echelles)
                if entree is not None:
                    sorties.append(entree)
    return sorties


def _commande(verdict: dict, appareils: dict, pourcentages: dict, echelles: dict[str, int]) -> Appareil:
    appareil = appareils.get(verdict["device_id"])
    params = verdict["params"] or {}
    base = dict(device_id=verdict["device_id"], nom=appareil.name if appareil else verdict["device_id"],
                action=verdict["action"], resultat=verdict["verdict"], raison=verdict["raison"])
    if PARAM_APPAREIL in params:
        brut = params[PARAM_APPAREIL]
        pct = pourcentages.get((verdict["device_id"], brut))
        if pct is None and echelles.get(verdict["device_id"]):
            pct = round(brut * 100 / echelles[verdict["device_id"]])
        return Appareil(**base, grandeur="luminosité", valeur=pct, unite="%", valeur_appareil=brut,
                        echelle_appareil=f"0-{echelles[verdict['device_id']]}"
                        if verdict["device_id"] in echelles else None)
    for cle, brut in params.items():
        if cle in UNITES and _nombre(brut):
            return Appareil(**base, grandeur=GRANDEURS[cle], valeur=brut, unite=UNITES[cle], valeur_appareil=brut)
    return Appareil(**base)


def construire_appareils(messages: list, etapes: list[dict], appareils: dict, pourcentages: dict,
                         echelles: dict[str, int]) -> list[Appareil]:
    commandes = [_commande(e, appareils, pourcentages, echelles) for e in etapes if e["type"] == "verdict"]
    return [*commandes, *_lectures(messages, appareils, echelles)]


def _contient(texte: str, entree: Appareil) -> bool:
    if entree.valeur is None or entree.unite is None:
        return True
    return re.search(rf"(?<![\d.]){re.escape(_formater(entree.valeur))}\s*{re.escape(entree.unite)}", texte) is not None


def _phrase(entree: Appareil) -> str:
    return f"{entree.nom} : {entree.grandeur} {_formater(entree.valeur)} {entree.unite}."


def completer(message: str, appareils: list[Appareil]) -> str:
    """Append the code's own sentence for every value+unit the model's message leaves out."""
    manquants = [_phrase(a) for a in appareils if not _contient(message, a)]
    return " ".join([message.strip(), *manquants]).strip()


def statut_depuis_code(statut_graphe: str, appareils: list[Appareil], question: str | None) -> str:
    if question:
        return "question"
    if statut_graphe == "no_action" and not appareils:
        return "hors_maison"
    return STATUTS_CODE.get(statut_graphe, "refuse")


def brouillon(messages: list) -> str:
    for message in reversed(messages):
        if isinstance(message, AIMessage) and not message.tool_calls and message.name != "reflexion":
            return message.content if isinstance(message.content, str) else str(message.content)
    return ""


def phrase_type(statut: str, appareils: list[Appareil]) -> str:
    if statut == "fait":
        return "C'est fait."
    if statut == "deja_fait":
        return "C'est déjà le cas. " + " ".join(f"{a.nom} : {a.grandeur} {_formater(a.valeur)}"
                                               f"{' ' + a.unite if a.unite else ''}." for a in appareils)
    if statut == "hors_maison":
        return "Je ne m'occupe que de la maison."
    if statut == "refuse":
        raisons = " ".join(a.raison for a in appareils if a.raison)
        return f"Je n'ai pas pu tout faire. {raisons}".strip()
    return "Je n'ai rien à signaler."


