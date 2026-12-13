"""Inventaire en français : catalogue par type et par action, bornes tirées des schémas d'action.
Les noms et les pièces sont des données non fiables : ils sont nettoyés et bornés avant tout usage."""
from typing import NamedTuple

from app.agent.conversion import PARAM_APPAREIL, PARAM_POURCENTAGE
from app.core.sanitize import sanitize_text

NOM_MAX = 60


class TypeAppareil(NamedTuple):
    nom: str
    objet: str
    mots: tuple[str, ...]


TYPES = {
    "on_off_light": TypeAppareil("Lampe", "la lampe", ("lampe", "lumiere", "eclairage", "ampoule", "luminaire")),
    "dimmable_light": TypeAppareil("Lampe", "la lampe", ("lampe", "lumiere", "eclairage", "ampoule", "luminaire")),
    "thermostat": TypeAppareil("Thermostat", "le thermostat", ("thermostat", "chauffage", "radiateur")),
    "cover": TypeAppareil("Store", "le store", ("store", "volet", "rideau")),
    "light_sensor": TypeAppareil("Capteur de luminosité", "le capteur de luminosité", ("capteur",)),
    "motion_sensor": TypeAppareil("Capteur de mouvement", "le capteur de mouvement", ("capteur", "mouvement", "presence")),
    "door_lock": TypeAppareil("Serrure", "la serrure", ("serrure", "verrou", "porte")),
    "plug": TypeAppareil("Prise", "la prise", ("prise",)),
}
MOTS_FAIBLES = {"luminosite": ("dimmable_light", "light_sensor"), "temperature": ("thermostat",)}

ACTIONS = {
    "turn_on": "allumer {objet}",
    "turn_off": "éteindre {objet}",
    "set_brightness": "choisir le niveau de luminosité de {objet}",
    "set_temperature": "choisir la température de {objet}",
    "open": "ouvrir {objet}",
    "close": "fermer {objet}",
    "lock": "verrouiller {objet}",
    "unlock": "déverrouiller {objet}",
}
UNITES = {PARAM_POURCENTAGE: "%", "temperature": "°C"}
TYPES_JSON = {"integer": "entier", "number": "nombre", "string": "texte", "boolean": "vrai/faux"}


def _nombre(valeur) -> str:
    return f"{valeur:g}"


def _parametres(action: dict) -> list[dict]:
    """Parameters the model must send: the device-scale brightness is shown as the percentage the code converts."""
    proprietes = (action.get("params") or {}).get("properties") or {}
    parametres = []
    for nom, schema in proprietes.items():
        if nom == PARAM_APPAREIL:
            schema = {"type": "integer", "minimum": 0, "maximum": 100}
            nom = PARAM_POURCENTAGE
        parametres.append({"nom": nom, "type": schema.get("type"), "min": schema.get("minimum"),
                           "max": schema.get("maximum"), "valeurs": schema.get("enum")})
    return parametres


def _plage(parametre: dict) -> str:
    unite = f" {UNITES[parametre['nom']]}" if parametre["nom"] in UNITES else ""
    if parametre["min"] is not None and parametre["max"] is not None:
        return f"de {_nombre(parametre['min'])} à {_nombre(parametre['max'])}{unite}"
    if parametre["valeurs"]:
        return "parmi " + ", ".join(str(v) for v in parametre["valeurs"])
    return unite.strip()


def decrire_action(action: dict, type_appareil: str) -> str:
    modele = ACTIONS.get(action["action"])
    objet = TYPES[type_appareil].objet if type_appareil in TYPES else "l'appareil"
    label = action.get("label")
    phrase = modele.format(objet=objet).replace(" de le ", " du ") if modele else (label if label and label != action["action"] else "")
    parametres = _parametres(action)
    plages = ", ".join(p for p in (_plage(parametre) for parametre in parametres) if p)
    phrase = f"{phrase}, {plages}" if phrase and plages else phrase or plages
    signature = ""
    if parametres:
        corps = ", ".join(f'"{p["nom"]}": {TYPES_JSON.get(p["type"], "valeur")}' for p in parametres)
        signature = " {" + corps + "}"
    fleche = f"{phrase} → " if phrase else ""
    return f"{fleche}{action['action']}{signature}"


def nom_court(texte: str) -> str:
    """The name as shown to the habitant: no more than NOM_MAX characters, cut before any parenthesis or colon."""
    texte = sanitize_text(texte or "")
    for coupure in "(:":
        texte = texte.split(coupure)[0]
    return texte.strip()[:NOM_MAX].strip()


def noms_appareils(maison: dict) -> dict[str, str]:
    """device id -> French name. Without a human name the type's name is used; duplicates get their id."""
    noms = {}
    for device in maison["devices"]:
        nom = nom_court(device.get("name") or "")
        if not nom or nom == device["id"]:
            nom = TYPES[device["type"]].nom if device["type"] in TYPES else device["type"]
        noms[device["id"]] = nom
    comptes: dict[tuple[str, str], int] = {}
    for device in maison["devices"]:
        cle = (noms[device["id"]], device["room_id"])
        comptes[cle] = comptes.get(cle, 0) + 1
    return {device["id"]: f"{noms[device['id']]} {device['id']}"
            if comptes[(noms[device["id"]], device["room_id"])] > 1 else noms[device["id"]]
            for device in maison["devices"]}


def nom_piece(texte: str) -> str:
    return nom_court(texte)


def resume_maison(maison: dict) -> str:
    pieces = {room["id"]: nom_piece(room["name"]) for room in maison["home"]["rooms"]}
    noms = noms_appareils(maison)
    lignes = []
    for device in maison["devices"]:
        actions = " ; ".join(decrire_action(a, device["type"]) for a in device["actions"]) \
            or "aucune commande, capteur en lecture seule"
        lignes.append(f"- {device['id']} — {noms[device['id']]} ({pieces[device['room_id']]}) : {actions}")
    return "\n".join(lignes)
