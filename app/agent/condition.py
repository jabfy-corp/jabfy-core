"""Conditions « si … alors … » : le code compare l'état lu à la valeur écrite par le modèle et décide."""
import re
from dataclasses import dataclass

from app.agent.plan import Si
from app.agent.reponse import ETATS

FAMILLES = ({"ON", "OFF"}, {"LOCKED", "UNLOCKED", "LOCK", "UNLOCK"}, {"OPEN", "CLOSED"})
NOMBRE = re.compile(r"-?\d+(?:[.,]\d+)?")
EN_CLAIR = {"inferieur": "moins de", "superieur": "plus de"}


@dataclass(frozen=True)
class Verdict:
    resultat: str  # "vrai" | "faux" | "question"
    texte: str = ""


def _etat_nomme(valeur: str | None) -> str | None:
    brut = (valeur or "").strip()
    if brut.upper() in ETATS:
        return brut.upper()
    return next((cle for cle, clair in ETATS.items() if clair == brut.lower()), None)


def _nombre(brut) -> float | None:
    if isinstance(brut, bool):
        return None
    if isinstance(brut, (int, float)):
        return float(brut)
    trouve = NOMBRE.search(str(brut)) if brut is not None else None
    return float(trouve.group().replace(",", ".")) if trouve else None


CLES_MESURE = ("local_temperature", "temperature")


def _mesure(etat: dict) -> float | None:
    for cle in CLES_MESURE:
        if cle in etat and _nombre(etat[cle]) is not None:
            return _nombre(etat[cle])
    nombres = [v for v in etat.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return float(nombres[0]) if len(nombres) == 1 else None


def _forme(x: float) -> str:
    return str(int(x)) if x == int(x) else str(x).replace(".", ",")


def evaluer(si: Si, etat: dict, nom: str) -> Verdict:
    """`etat` : l'état lu de l'appareil de la condition ; `nom` : son nom en français."""
    if si.comparaison == "egal":
        voulu, courant = _etat_nomme(si.valeur), _etat_nomme(str(etat.get("state"))) if etat.get("state") else None
        if voulu is None or courant is None or not any({voulu, courant} <= famille for famille in FAMILLES):
            return Verdict("question", f"Je ne peux pas comparer l'état de {nom} à « {si.valeur} » : "
                                       f"que voulez-vous vérifier exactement ?")
        if ETATS[voulu] == ETATS[courant]:
            return Verdict("vrai")
        return Verdict("faux", f"{nom} est {ETATS[courant]}, pas {ETATS[voulu]}")
    seuil, mesure = _nombre(si.valeur), _mesure(etat)
    if seuil is None or mesure is None:
        return Verdict("question", f"Je ne peux pas comparer la mesure de {nom} à « {si.valeur} » : "
                                   f"que voulez-vous vérifier exactement ?")
    if (mesure < seuil) if si.comparaison == "inferieur" else (mesure > seuil):
        return Verdict("vrai")
    return Verdict("faux", f"la mesure de {nom} est {_forme(mesure)}, pas {EN_CLAIR[si.comparaison]} {_forme(seuil)}")


def lu(si: Si, etat: dict) -> str:
    """La valeur lue, en clair, pour le panneau."""
    if si.comparaison == "egal":
        courant = _etat_nomme(str(etat.get("state"))) if etat.get("state") else None
        return ETATS[courant] if courant else "inconnu"
    mesure = _mesure(etat)
    return _forme(mesure) if mesure is not None else "inconnu"
