"""Inventaire en français : catalogue par type et par action, bornes tirées des schémas d'action.
Les noms et les pièces sont des données non fiables : ils sont nettoyés et bornés avant tout usage."""
import unicodedata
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
    "dimmer_light": TypeAppareil("Lampe", "la lampe", ("lampe", "lumiere", "eclairage", "ampoule", "luminaire")),
    "thermostat": TypeAppareil("Thermostat", "le thermostat", ("thermostat", "chauffage", "radiateur")),
    "cover": TypeAppareil("Store", "le store", ("store", "volet", "rideau")),
    "light_sensor": TypeAppareil("Capteur de luminosité", "le capteur de luminosité", ("capteur",)),
    "motion_sensor": TypeAppareil("Capteur de mouvement", "le capteur de mouvement", ("capteur", "mouvement", "presence")),
    "door_lock": TypeAppareil("Serrure", "la serrure", ("serrure", "verrou", "porte")),
    "plug": TypeAppareil("Prise", "la prise", ("prise",)),
    "smart_plug": TypeAppareil("Prise", "la prise", ("prise",)),
    "rgb_bulb": TypeAppareil("Lampe", "la lampe", ("lampe", "lumiere", "eclairage", "ampoule", "luminaire")),
    "alarm_siren": TypeAppareil("Sirène", "la sirène", ("sirene", "alarme")),
    "temperature_sensor": TypeAppareil("Capteur de température", "le capteur de température", ("capteur",)),
}
MOTS_FAIBLES = {"luminosite": ("dimmable_light", "dimmer_light", "light_sensor"),
                "temperature": ("thermostat", "temperature_sensor")}
MOTS_GENERIQUES = ("appareil", "equipement")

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
LECTURES = {"state": "l'état", "temperature": "la température", "local_temperature": "la température",
            "occupied_heating_setpoint": "la consigne", "humidity": "l'humidité", "battery": "la batterie",
            "brightness": "la luminosité", "illuminance": "la luminosité ambiante",
            "power": "la puissance", "energy": "l'énergie"}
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


def decrire_lecture(device: dict) -> str:
    """What the agent can read on this device without commanding it: « lire la température du thermostat »."""
    grandeurs = list(dict.fromkeys(LECTURES[cle] for cle in device.get("state") or {} if cle in LECTURES))
    if not grandeurs:
        return ""
    objet = TYPES[device["type"]].objet if device["type"] in TYPES else "l'appareil"
    liste = grandeurs[0] if len(grandeurs) == 1 else ", ".join(grandeurs[:-1]) + f" et {grandeurs[-1]}"
    return f"lire {liste} de {objet}".replace(" de le ", " du ")


def nom_court(texte: str) -> str:
    """The name as shown to the habitant: no more than NOM_MAX characters, cut before any parenthesis or colon."""
    texte = sanitize_text(texte or "")
    for coupure in "(:":
        texte = texte.split(coupure)[0]
    return texte.strip()[:NOM_MAX].strip()


def _mot_sans_accent(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texte.lower()) if not unicodedata.combining(c))


def types_du_mot(mot: str) -> set[str]:
    """Types whose words start like this word: « lamp » -> the lamp types, « prise » -> plug."""
    return {t for t, fiche in TYPES.items() if any(m.startswith(mot) or mot.startswith(m) for m in fiche.mots)} if len(mot) > 2 else set()


IDENTIFIANTS = {"front_door": "Porte d'entrée", "back_door": "Porte de derrière", "garage_door": "Porte du garage"}
ARTICLES = {"lampe": "la", "porte": "la", "prise": "la", "serrure": "la", "sirène": "la", "alarme": "l'",
            "thermostat": "le", "store": "le", "capteur": "le", "volet": "le", "rideau": "le", "radiateur": "le"}


def avec_article(nom: str) -> str:
    """« Lampe 2 » -> « La lampe 2 », « Porte d'entrée » -> « La porte d'entrée »; an unknown noun stays as it is."""
    premier = nom.split(" ")[0].lower() if nom else ""
    article = ARTICLES.get(premier)
    if article is None:
        return nom
    corps = nom[0].lower() + nom[1:]
    return f"{article.capitalize()}{corps}" if article.endswith("'") else f"{article.capitalize()} {corps}"


def nom_francais(device_id: str, nom: str | None, type_appareil: str) -> str:
    """The name shown to the habitant: the device name, or one derived from its id when the name is the id."""
    nom = nom_court(nom or "")
    return nom if nom and nom != device_id else nom_depuis_identifiant({"id": device_id, "type": type_appareil})


def nom_depuis_identifiant(device: dict) -> str:
    """Human name for a device whose name is its id: « lamp_1 » -> « Lampe 1 », « prise_cafe » -> « Prise cafe »."""
    if device["id"] in IDENTIFIANTS:
        return IDENTIFIANTS[device["id"]]
    mots = [m for m in device["id"].split("_") if m]
    if not mots:
        return TYPES[device["type"]].nom if device["type"] in TYPES else device["type"]
    candidats = types_du_mot(_mot_sans_accent(mots[0]))
    if not candidats:
        return " ".join(mots).capitalize()
    type_nom = device["type"] if device["type"] in candidats else sorted(candidats)[0]
    nom = TYPES[type_nom].nom
    deja = set(_mot_sans_accent(nom).split())
    return " ".join([nom] + [m for m in mots[1:] if _mot_sans_accent(m) not in deja])


def noms_appareils(maison: dict) -> dict[str, str]:
    """device id -> French name. Without a human name (or when the name is the id) it is derived from the id; duplicates get their id."""
    noms = {}
    for device in maison["devices"]:
        nom = nom_court(device.get("name") or "")
        if not nom or nom == device["id"]:
            nom = nom_depuis_identifiant(device)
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


def resume_maison(maison: dict, fiches: dict[str, str] | None = None) -> str:
    pieces = {room["id"]: nom_piece(room["name"]) for room in maison["home"]["rooms"]}
    noms = noms_appareils(maison)
    lignes = []
    for device in maison["devices"]:
        commandes = [decrire_action(a, device["type"]) for a in device["actions"]]
        lecture = decrire_lecture(device)
        actions = " ; ".join([*commandes, *([lecture] if lecture else [])]) \
            or "aucune commande, capteur en lecture seule"
        fiche = (fiches or {}).get(device["id"])
        lignes.append(f"- {device['id']} — {noms[device['id']]} ({pieces[device['room_id']]}) : {actions}"
                      + (f" — fiche : {fiche}" if fiche else ""))
    return "\n".join(lignes)
