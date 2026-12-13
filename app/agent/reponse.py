"""Final answer of the agent: a fixed schema. The model only writes `message` and `question`;
statut, devices, values and units come from the guard verdicts and the inventory snapshot."""
import json
import re
import unicodedata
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


MOTS_GRANDEURS = {"temperature": "temperature", "local_temperature": "temperature",
                  "occupied_heating_setpoint": "consigne", "humidity": "humidite", "battery": "batterie",
                  "brightness": "luminosite"}
MOTS_ETAT = ("etat", "allum", "etein", "ouv", "ferm", "verrouill", "lock")


def _sans_accents(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte.lower()) if unicodedata.category(c) != "Mn")


def _retenues(demande: str) -> set[str] | None:
    """Keys the request is about, or None when it names no quantity (then every reading of the device stays)."""
    texte = _sans_accents(demande)
    mots = {mot for mot in MOTS_GRANDEURS.values() if mot in texte}
    if not mots:
        return None
    cles = {cle for cle, mot in MOTS_GRANDEURS.items() if mot in mots}
    if any(mot in texte for mot in MOTS_ETAT):
        cles.add("state")
    return cles


def _lectures(messages: list, appareils: dict, echelles: dict[str, int], demande: str = "") -> list[Appareil]:
    retenues = _retenues(demande)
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
                if retenues is not None and cle not in retenues:
                    continue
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
        pct = pourcentages.get((verdict["device_id"], brut)) if _nombre(brut) else None
        if pct is None and _nombre(brut) and echelles.get(verdict["device_id"]):
            pct = round(brut * 100 / echelles[verdict["device_id"]])
        return Appareil(**base, grandeur="luminosité", valeur=pct, unite="%" if pct is not None else None,
                        valeur_appareil=brut if _nombre(brut) else None,
                        echelle_appareil=f"0-{echelles[verdict['device_id']]}"
                        if verdict["device_id"] in echelles else None)
    for cle, brut in params.items():
        if cle in UNITES and _nombre(brut):
            return Appareil(**base, grandeur=GRANDEURS[cle], valeur=brut, unite=UNITES[cle], valeur_appareil=brut)
    return Appareil(**base)


def construire_appareils(messages: list, etapes: list[dict], appareils: dict, pourcentages: dict,
                         echelles: dict[str, int], demande: str = "") -> list[Appareil]:
    commandes = [_commande(e, appareils, pourcentages, echelles) for e in etapes if e["type"] == "verdict"]
    return [*commandes, *_lectures(messages, appareils, echelles, demande)]


MESURE = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(°\s*C|°|%|degrés?)", re.IGNORECASE)
APPLIQUEES = ("executee", "lu")


def _unite_normale(unite: str) -> str:
    return "%" if unite == "%" else "°C"


def _mesures(texte: str) -> set[tuple[float, str]]:
    return {(float(nombre.replace(",", ".")), _unite_normale(unite)) for nombre, unite in MESURE.findall(texte)}


def _chiffree(entree: Appareil) -> bool:
    return _nombre(entree.valeur) and entree.unite is not None


def _phrase(entree: Appareil) -> str:
    valeur = f"{_formater(entree.valeur)} {entree.unite}" if entree.unite else _formater(entree.valeur)
    return f"{entree.nom} : {entree.grandeur} {valeur}."


def completer(message: str, appareils: list[Appareil], repli: str = "") -> str:
    """The message keeps only figures that are facts: otherwise the code's own sentence replaces it.
    The code then adds the value of every applied command or reading the message leaves out;
    a refused or invalid command never gets a value sentence."""
    connues = {(float(a.valeur), _unite_normale(a.unite)) for a in appareils if _chiffree(a)}
    remplace = bool(_mesures(message) - connues)
    texte = repli if remplace else message
    presentes = _mesures(texte)
    ajouts = [_phrase(a) for a in appareils if a.resultat in APPLIQUEES and a.valeur is not None
              and (remplace or (_chiffree(a) and (float(a.valeur), _unite_normale(a.unite)) not in presentes))]
    return " ".join([texte.strip(), *ajouts]).strip()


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
        return "C'est déjà le cas. " + " ".join(_phrase(a) for a in appareils)
    if statut == "hors_maison":
        return "Je ne m'occupe que de la maison."
    if statut == "info" and any(a.resultat == "lu" for a in appareils):
        return ""
    if statut == "refuse":
        raisons = " ".join(a.raison for a in appareils if a.raison)
        return f"Je n'ai pas pu tout faire. {raisons}".strip()
    return "Je n'ai rien à signaler."


