"""Final answer of the agent: a fixed schema. The model only writes `message` and `question`;
statut, devices, values and units come from the guard verdicts and the inventory snapshot."""
import json
import re
import unicodedata
from typing import Any, Literal

from langchain_core.messages import AIMessage, ToolMessage
from pydantic import BaseModel, ConfigDict, Field

from app.agent.conversion import PARAM_APPAREIL
from app.agent.inventaire import avec_article, nom_francais

LU = "lu"
UNITES = {"temperature": "°C", "local_temperature": "°C", "occupied_heating_setpoint": "°C",
          "humidity": "%", "battery": "%", "brightness": "%", "illuminance": "lux", "power": "W", "energy": "kWh"}
GRANDEURS = {"temperature": "température", "local_temperature": "température",
             "occupied_heating_setpoint": "consigne", "humidity": "humidité", "battery": "batterie",
             "brightness": "luminosité", "illuminance": "luminosité ambiante", "power": "puissance", "energy": "énergie"}
MESURES_BRANCHEES = ("power", "energy")
MOTS_PUISSANCE = ("consomm", "puissance", "watt")
MOTS_ENERGIE = ("energie", "kwh")
ETATS = {"ON": "allumée", "OFF": "éteinte", "LOCKED": "verrouillée", "UNLOCKED": "déverrouillée",
         "OPEN": "ouverte", "CLOSED": "fermée", "LOCK": "verrouillée", "UNLOCK": "déverrouillée"}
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
    resultat: Literal["executee", "refusee", "invalide", "echec", "lu", "non_tentee"]
    raison: str | None = None
    objet_mesure: str | None = None
    possessif: Literal["ton", "ta"] = "ton"


class ReponseAgent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statut: Literal["fait", "deja_fait", "refuse", "info", "question", "incompris", "hors_maison"]
    message: str
    appareils: list[Appareil] = Field(default_factory=list)
    question: str | None = None


def _nombre(valeur: Any) -> bool:
    return isinstance(valeur, (int, float)) and not isinstance(valeur, bool)


def _formater(valeur: Any) -> str:
    texte = str(int(valeur)) if isinstance(valeur, float) and valeur.is_integer() else str(valeur)
    return texte.replace(".", ",") if _nombre(valeur) else texte


class NomObjet(str):
    """Nom d'un objet branché, avec le possessif que l'habitant emploie pour lui."""
    possessif = "ton"

    def __new__(cls, nom: str, possessif: str = "ton"):
        objet = super().__new__(cls, nom)
        objet.possessif = possessif
        return objet


def objets_mesures(fiches) -> dict[str, NomObjet]:
    return {f.id: NomObjet(f.feature_of_interest.name, f.feature_of_interest.possessif)
            for f in fiches if f.feature_of_interest is not None}


def _nom(appareil) -> str:
    return nom_francais(appareil.id, appareil.name, getattr(appareil, "type", ""))


def _entree_etat(appareil, cle: str, brut: Any, echelles: dict[str, int],
                 mesures: dict[str, str] | None = None) -> Appareil | None:
    if cle == "state":
        return Appareil(device_id=appareil.id, nom=_nom(appareil), action="lire_etat", grandeur="état",
                        valeur=ETATS.get(str(brut), str(brut)), valeur_appareil=str(brut), resultat=LU)
    if cle not in UNITES or not _nombre(brut):
        return None
    valeur, echelle = brut, None
    if cle == "brightness" and appareil.id in echelles and echelles[appareil.id]:
        valeur = round(brut * 100 / echelles[appareil.id])
        echelle = f"0-{echelles[appareil.id]}"
    objet = (mesures or {}).get(appareil.id) if cle in MESURES_BRANCHEES else None
    return Appareil(device_id=appareil.id, nom=_nom(appareil), action="lire_etat", grandeur=GRANDEURS[cle],
                    valeur=valeur, unite=UNITES[cle], valeur_appareil=brut, echelle_appareil=echelle,
                    resultat=LU, objet_mesure=str(objet) if objet else None,
                    possessif=getattr(objet, "possessif", "ton"))


MOTS_GRANDEURS = {"temperature": "temperature", "local_temperature": "temperature",
                  "occupied_heating_setpoint": "consigne", "humidity": "humidite", "battery": "batterie",
                  "brightness": "luminosite", "illuminance": "luminosite"}
MOTS_ETAT = ("etat", "allum", "etein", "ouv", "ferm", "verrouill", "lock")


def _sans_accents(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte.lower()) if unicodedata.category(c) != "Mn")


def _retenues(demande: str) -> set[str] | None:
    """Keys the request is about, or None when it names no quantity (then every reading of the device stays)."""
    texte = _sans_accents(demande)
    mots = {mot for mot in MOTS_GRANDEURS.values() if mot in texte}
    energie = any(mot in texte for mot in MOTS_ENERGIE)
    puissance = not energie and any(mot in texte for mot in MOTS_PUISSANCE)
    if not mots and not energie and not puissance:
        return None
    cles = {cle for cle, mot in MOTS_GRANDEURS.items() if mot in mots}
    cles |= {"energy"} if energie else {"power"} if puissance else set()
    if any(mot in texte for mot in MOTS_ETAT):
        cles.add("state")
    return cles


def _lectures(messages: list, appareils: dict, echelles: dict[str, int], demande: str = "",
              mesures: dict[str, str] | None = None) -> list[Appareil]:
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
                entree = _entree_etat(appareils[fiche["id"]], cle, brut, echelles, mesures)
                if entree is not None:
                    sorties.append(entree)
    return sorties


def _commande(verdict: dict, appareils: dict, pourcentages: dict, echelles: dict[str, int]) -> Appareil:
    appareil = appareils.get(verdict["device_id"])
    params = verdict["params"] or {}
    base = dict(device_id=verdict["device_id"], nom=_nom(appareil) if appareil else verdict["device_id"],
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
                         echelles: dict[str, int], demande: str = "",
                         mesures: dict[str, str] | None = None) -> list[Appareil]:
    commandes = [_commande(e, appareils, pourcentages, echelles) for e in etapes if e["type"] == "verdict"]
    return [*commandes, *_lectures(messages, appareils, echelles, demande, mesures)]


MESURE = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(°\s*C|°|%|degrés?|lux|(?:kWh|kW|watts?|W)(?![A-Za-zÀ-ÿ]))",
                    re.IGNORECASE)
UNITES_ELECTRIQUES = {"w": "W", "watt": "W", "watts": "W", "kw": "kW", "kwh": "kWh"}
APPLIQUEES = ("executee", "lu")


def _unite_normale(unite: str) -> str:
    if unite in ("%", "lux", "W", "kW", "kWh"):
        return unite
    return UNITES_ELECTRIQUES.get(unite.lower(), "°C")


def _comparable(valeur: float, unite: str) -> tuple[float, str]:
    """kW et W sont la même grandeur : 0,085 kW vaut 85 W."""
    return (round(valeur * 1000, 6), "W") if unite == "kW" else (valeur, unite)


def _mesures(texte: str) -> set[tuple[float, str]]:
    return {_comparable(float(nombre.replace(",", ".")), _unite_normale(unite))
            for nombre, unite in MESURE.findall(texte)}


def _chiffree(entree: Appareil) -> bool:
    return _nombre(entree.valeur) and entree.unite is not None


def _phrase_mesure(entree: Appareil) -> str:
    """« Ton PC (mesuré par la prise du salon) consomme 85 W. » : la mesure vient de la prise, pas du PC."""
    feminin = entree.possessif == "ta"
    verbe = "a consommé" if entree.grandeur == "énergie" else "consomme"
    capteur = avec_article(entree.nom)
    return (f"{entree.possessif.capitalize()} {entree.objet_mesure} "
            f"({'mesurée' if feminin else 'mesuré'} par {capteur[0].lower() + capteur[1:]}) "
            f"{verbe} {_formater(entree.valeur)} {entree.unite}.")


def _phrase(entree: Appareil) -> str:
    if entree.objet_mesure:
        return _phrase_mesure(entree)
    valeur = f"{_formater(entree.valeur)} {entree.unite}" if entree.unite else _formater(entree.valeur)
    return f"{entree.nom} : {entree.grandeur} {valeur}."


def _phrase_deja_fait(entree: Appareil) -> str:
    if entree.objet_mesure:
        return _phrase_mesure(entree)
    if entree.grandeur == "état":
        return f"{avec_article(entree.nom)} est {entree.valeur}."
    valeur = f"{_formater(entree.valeur)} {entree.unite}" if entree.unite else _formater(entree.valeur)
    return f"{avec_article(entree.nom)} a une {entree.grandeur} de {valeur}."


def completer(message: str, appareils: list[Appareil], repli: str = "") -> str:
    """The message is kept only if every figure it gives is a fact and every applied figure is in it;
    otherwise the code's own sentence replaces it whole: `repli` then the value of each applied command or
    reading. A refused or invalid command never gets a value sentence."""
    connues = {_comparable(float(a.valeur), _unite_normale(a.unite)) for a in appareils if _chiffree(a)}
    attendues = {_comparable(float(a.valeur), _unite_normale(a.unite)) for a in appareils
                 if a.resultat in APPLIQUEES and _chiffree(a)}
    presentes = _mesures(message)
    if not (presentes - connues) and attendues <= presentes:
        return message.strip()
    phrases = [_phrase(a) for a in appareils if a.resultat in APPLIQUEES and a.valeur is not None]
    return " ".join([repli.strip(), *phrases]).strip()


def _nom_valeur(entree: Appareil) -> str:
    return f"{entree.nom} ({_formater(entree.valeur)} {entree.unite})" if _chiffree(entree) else entree.nom


def non_tentees(commandes: list[dict], verdicts: list[dict], appareils: dict) -> list[Appareil]:
    """Commands of a batch the guard never reached because an earlier one was refused or failed."""
    restantes = list(commandes)
    for verdict in verdicts:
        cle = (verdict["device_id"], verdict["action"])
        index = next((i for i, c in enumerate(restantes) if (c["device_id"], c["action"]) == cle), None)
        if index is not None:
            del restantes[index]
    return [Appareil(device_id=c["device_id"], nom=_nom(appareils[c["device_id"]]) if c["device_id"] in appareils
                     else c["device_id"], action=c["action"], resultat="non_tentee",
                     raison="Non tentée : une commande précédente du lot a été refusée.") for c in restantes]


def phrase_lot_interrompu(appareils: list[Appareil]) -> str:
    """What was done, refused and not attempted, written by the code from the verdicts."""
    faits = [_nom_valeur(a) for a in appareils if a.resultat == "executee"]
    refusees = [f"{_nom_valeur(a)}{' : ' + a.raison if a.raison else ''}" for a in appareils
                if a.resultat in ("refusee", "invalide", "echec")]
    pas_tentees = [_nom_valeur(a) + (f" ({a.raison})" if a.raison and not a.raison.startswith("Non tentée") else "")
                   for a in appareils if a.resultat == "non_tentee"]
    parties = [f"{titre} : {sep.join(noms)}." for titre, noms, sep in
               (("Fait", faits, ", "), ("Refusé", refusees, "; "), ("Non tentée", pas_tentees, ", ")) if noms]
    return " ".join(parties)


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


def lecture_fidele(message: str, lues: list[Appareil]) -> bool:
    """True when the message gives each reading in French and names no raw identifier or raw state."""
    texte = message.lower()
    for entree in lues:
        bruts = {entree.device_id.lower(), *([str(entree.valeur_appareil).lower()]
                                               if isinstance(entree.valeur_appareil, str) else [])}
        if any(re.search(rf"(?<!\w){re.escape(brut)}(?!\w)", texte) for brut in bruts if brut != str(entree.valeur).lower()):
            return False
        if str(entree.valeur).lower() not in texte and not _chiffree(entree):
            return False
    return True


def phrase_lecture(appareils: list[Appareil]) -> str:
    return " ".join(_phrase_deja_fait(a) for a in appareils) or "Je ne peux rien lire sur cet appareil."


def phrase_type(statut: str, appareils: list[Appareil]) -> str:
    if statut == "fait":
        return "C'est fait."
    if statut == "deja_fait":
        return "C'est déjà le cas : " + " ".join(_phrase_deja_fait(a) for a in appareils)
    if statut == "hors_maison":
        return "Je ne m'occupe que de la maison."
    if statut == "info" and any(a.resultat == "lu" for a in appareils):
        return ""
    if statut == "refuse":
        raisons = " ".join(a.raison for a in appareils if a.raison)
        return f"Je n'ai pas pu tout faire. {raisons}".strip()
    return "Je n'ai rien à signaler."


