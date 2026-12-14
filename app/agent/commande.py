"""Commandes écrites par le code : quand chaque cible du plan est résolue, le nom du paramètre vient du schéma de
l'appareil et la valeur passe par conversion.py. Le modèle n'écrit plus l'appel d'outil."""
from typing import NamedTuple

from app.agent.inventaire import nom_court
from app.agent.conversion import PARAM_APPAREIL, pourcentage_vers_echelle
from app.agent.plan import cibles_lecture, lecture_seule

COMMANDES, QUESTION, MODELE = "commandes", "question", "modele"


class Lot(NamedTuple):
    statut: str
    commandes: list[dict]
    pourcentages: dict[tuple[str, int], float]
    question: str | None = None


def _bornes(schema: dict, unite: str) -> str:
    bas, haut = schema.get("minimum"), schema.get("maximum")
    return f"de {bas:g} à {haut:g} {unite}".strip() if bas is not None and haut is not None else "valide"


def _commande(appareil, cible, echelles: dict[str, int]):
    """(params, pourcentage) for one target, 'question' text when a numeric value is missing or out of bounds,
    None when the model must still decide: non-numeric setting, or a value the action has no parameter for."""
    action = next((a for a in appareil.actions if a.action == cible.action), None)
    if action is None:
        return None
    proprietes = (action.params or {}).get("properties") or {}
    if not proprietes:
        return None if cible.valeur not in (None, "") else ({}, None)
    if len(proprietes) != 1:
        return None
    nom, schema = next(iter(proprietes.items()))
    if nom != PARAM_APPAREIL and schema.get("type") not in ("number", "integer"):
        return None
    pct = None
    valeur = cible.valeur
    if isinstance(valeur, str):
        try:
            valeur = float(valeur.replace(",", "."))
        except ValueError:
            valeur = None
    plage = "de 0 à 100 %" if nom == PARAM_APPAREIL else _bornes(schema, cible.unite or "")
    question = f"Quelle valeur voulez-vous pour {nom_court(appareil.name)}, {plage} ?"
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return question
    if nom == PARAM_APPAREIL:
        if appareil.id not in echelles:
            return None
        try:
            pct, valeur = valeur, pourcentage_vers_echelle(valeur, echelles[appareil.id])
        except ValueError:
            return question
    if schema.get("type") == "integer" and isinstance(valeur, float):
        if not valeur.is_integer():
            return question
        valeur = int(valeur)
    if not (schema.get("minimum", valeur) <= valeur <= schema.get("maximum", valeur)):
        return question
    if schema.get("enum") and valeur not in schema["enum"]:
        return question
    return {nom: valeur}, pct


def _coerce(schema: dict, brut):
    """The value of a model proposal read as the schema's type, or None when it does not fit."""
    type_ = schema.get("type")
    texte = str(brut).strip()
    if type_ in ("number", "integer"):
        try:
            valeur = float(texte.replace(",", "."))
        except ValueError:
            return None
        if type_ == "integer":
            return int(valeur) if valeur.is_integer() else None
        return valeur
    if type_ == "boolean":
        return {"true": True, "vrai": True, "false": False, "faux": False}.get(texte.lower())
    return texte


def valider_params(action, paires: list[tuple[str, object]], appareil) -> dict | str:
    """Params the model proposed, checked by the code against the action's schema: the params, or a question."""
    schema = action.params or {}
    proprietes = schema.get("properties") or {}
    question = f"Quel réglage voulez-vous pour {nom_court(appareil.name)} ({action.action}) ?"
    params = {}
    for nom, brut in paires:
        if nom not in proprietes:
            return question
        valeur = _coerce(proprietes[nom], brut)
        propre = proprietes[nom]
        if valeur is None or isinstance(valeur, bool) != (propre.get("type") == "boolean"):
            return question
        if isinstance(valeur, (int, float)) and not isinstance(valeur, bool) \
                and not (propre.get("minimum", valeur) <= valeur <= propre.get("maximum", valeur)):
            return question
        if propre.get("enum") and valeur not in propre["enum"]:
            return f"Quelle valeur pour {nom} : {', '.join(map(str, propre['enum']))} ?"
        params[nom] = valeur
    if set(schema.get("required") or []) - set(params):
        return question
    return params


def a_proposer(plan, contexte, echelles: dict[str, int]) -> list:
    """Targets the code cannot write alone (non-numeric or multi-parameter setting): the model may propose their values."""
    appareils = {d.id: d for d in contexte.devices}
    cibles = []
    for cible in plan.cibles:
        appareil = appareils.get(cible.device_id)
        if appareil is None or cible in cibles_lecture(plan):
            continue
        action = next((a for a in appareil.actions if a.action == cible.action), None)
        if action is not None and (action.params or {}).get("properties") \
                and _commande(appareil, cible, echelles) is None:
            cibles.append(cible)
    return cibles


def construire_lot(plan, contexte, echelles: dict[str, int], propositions: dict | None = None) -> Lot:
    """Commands for a command plan whose targets are all resolved; a question when a value is wrong or missing;
    the model only when a proposal is still to be asked (statut MODELE): it never writes the command itself."""
    appareils = {d.id: d for d in contexte.devices}
    if plan.intention != "commander" or not plan.cibles:
        return Lot(MODELE, [], {})
    commandes, pourcentages = [], {}
    if lecture_seule(plan):
        return Lot(MODELE, [], {})
    for cible in plan.cibles:
        if cible in cibles_lecture(plan):
            continue
        appareil = appareils.get(cible.device_id)
        if appareil is None:
            return Lot(MODELE, [], {})
        resultat = _commande(appareil, cible, echelles)
        if resultat is None:
            action = next((a for a in appareil.actions if a.action == cible.action), None)
            if action is None:
                return Lot(QUESTION, [], {}, f"{nom_court(appareil.name)} ne sait pas faire « {cible.action} ». Que voulez-vous ?")
            if not (action.params or {}).get("properties"):
                return Lot(QUESTION, [], {}, f"Quel réglage voulez-vous pour {nom_court(appareil.name)} ?")
            paires = (propositions or {}).get((cible.device_id, cible.action))
            if paires is None:
                return Lot(MODELE, [], {})
            resultat = valider_params(action, paires, appareil)
            resultat = resultat if isinstance(resultat, str) else (resultat, None)
        if isinstance(resultat, str):
            return Lot(QUESTION, [], {}, resultat)
        if resultat is None:
            return Lot(MODELE, [], {})
        params, pct = resultat
        commandes.append({"device_id": cible.device_id, "action": cible.action, "params": params,
                          "delay_ms": cible.attente_ms})
        if pct is not None:
            pourcentages[(cible.device_id, params[PARAM_APPAREIL])] = pct
    return Lot(COMMANDES, commandes, pourcentages)
