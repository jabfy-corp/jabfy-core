"""Trouver l'appareil : du code, aucun modèle. Les mots de la demande sont comparés aux appareils de l'inventaire
(identifiant, type, pièce, nom) ; le plan du modèle est vérifié ou corrigé avec ce résultat."""
import re
import unicodedata
from typing import NamedTuple

from app.agent.inventaire import MOTS_FAIBLES, TYPES, nom_court, noms_appareils
from app.agent.plan import MESSAGE_INTROUVABLE, QUESTION_PRECISER, QUESTION_REFORMULER, Cible, Plan

ARTICLES = {"le", "la", "les", "l", "un", "une"}
LOCATIFS = {"du", "des", "dans", "au", "aux", "sur", "d"}
LOCATIFS_AVEC_ARTICLE = {"de", "a"}
NEUTRES = {"maison", "piece", "niveau", "pourcent", "pourcentage", "pour", "cent", "degre", "degres", "etat"}
SEPARATEURS = re.compile(r"[,;]|\b(?:et|puis|ensuite)\b")
MOTS_NOM_MAX = 6


class Resolution(NamedTuple):
    statut: str
    ids: list[str]
    question: str | None = None


def normaliser(texte: str) -> list[str]:
    """Lower case, no accents, apostrophes as spaces, simple plural removed: « Lumières » -> « lumiere »."""
    sans_accent = "".join(c for c in unicodedata.normalize("NFKD", texte.lower()) if not unicodedata.combining(c))
    mots = re.findall(r"\w+", sans_accent.replace("'", " ").replace("’", " "))
    return [mot[:-1] if len(mot) > 3 and mot.endswith("s") and not mot.startswith("lamp_") else mot
            for mot in mots]


def _mots_courts(texte: str) -> set[str]:
    return set(normaliser(nom_court(texte))[:MOTS_NOM_MAX]) - ARTICLES - LOCATIFS - LOCATIFS_AVEC_ARTICLE


class Index:
    """What the habitant can say about each device, from the inventory only."""

    def __init__(self, maison: dict):
        self.appareils = maison["devices"]
        self.noms = noms_appareils(maison)
        self.pieces = {room["id"]: _mots_courts(room["name"]) for room in maison["home"]["rooms"]}
        self.mots_types = {mot: {t for t, fiche in TYPES.items() if mot in fiche.mots}
                           for fiche in TYPES.values() for mot in fiche.mots}
        tous_pieces = set().union(*self.pieces.values()) if self.pieces else set()
        self.specifiques = {d["id"]: _mots_courts(d.get("name") or "") - tous_pieces - set(self.mots_types)
                            - set(MOTS_FAIBLES) for d in self.appareils}
        self.identifiants = {d["id"]: normaliser(d["id"])[0] for d in self.appareils}
        self.connus = (set(self.mots_types) | set(MOTS_FAIBLES) | tous_pieces | NEUTRES | set(self.identifiants.values())
                       | set().union(*self.specifiques.values(), set()))


def _qualificatifs_inconnus(mots: list[str], connus: set[str]) -> bool:
    """True when a place or object named after « du », « de la », « dans le »... is unknown to the inventory."""
    for i, mot in enumerate(mots):
        if mot in LOCATIFS or (mot in LOCATIFS_AVEC_ARTICLE and i + 1 < len(mots) and mots[i + 1] in ARTICLES):
            suivants = [m for m in mots[i + 1:] if m not in ARTICLES]
            if suivants and not suivants[0].isdigit() and suivants[0] not in connus:
                return True
    return False


def _candidats(mots: list[str], index: Index, types_herites: set[str]) -> tuple[list[str], set[str]]:
    mentionnes = [d["id"] for d in index.appareils if index.identifiants[d["id"]] in mots]
    if mentionnes:
        return mentionnes, set()
    forts = {t for mot in mots for t in index.mots_types.get(mot, ())}
    faibles = {t for mot in mots for t in MOTS_FAIBLES.get(mot, ())}
    types = forts or faibles
    pieces = {i for i, noms in index.pieces.items() if noms & set(mots)}
    specifiques = set(mots) & set().union(*index.specifiques.values(), set())
    if not (types or pieces or specifiques):
        return [], set()
    if not types and not forts:
        types = types_herites
    if _qualificatifs_inconnus(mots, index.connus):
        return [], types
    trouves = [d["id"] for d in index.appareils
               if (not types or d["type"] in types) and (not pieces or d["room_id"] in pieces)
               and (not specifiques or index.specifiques[d["id"]] & specifiques)]
    return trouves, types


def resoudre(demande: str, maison: dict) -> Resolution:
    index = Index(maison)
    segments = [s for s in SEPARATEURS.split(demande.lower()) if s and s.strip()]
    ids: list[str] = []
    types: set[str] = set()
    for segment in segments:
        mots = normaliser(segment)
        trouves, types_segment = _candidats(mots, index, types)
        if not trouves and types_segment == set() and not _a_un_signal(mots, index):
            continue
        if not trouves:
            return Resolution("introuvable", [])
        types = types_segment or types
        if len(trouves) > 1:
            noms = [index.noms[i] for i in trouves]
            return Resolution("plusieurs", trouves, "Quel appareil voulez-vous dire : "
                              + ", ".join(noms[:-1]) + f" ou {noms[-1]} ?")
        ids += [i for i in trouves if i not in ids]
    return Resolution("un", ids) if ids else Resolution("introuvable", [])


def _a_un_signal(mots: list[str], index: Index) -> bool:
    return bool(set(mots) & (index.connus - NEUTRES)) or _qualificatifs_inconnus(mots, index.connus)


def trouver_appareil(plan: Plan, demande: str, maison: dict) -> Plan:
    """Check the model's plan against the request: not found -> reformulate, several -> ask, one -> keep or fix."""
    if plan.intention not in ("commander", "lire"):
        return plan
    resolution = resoudre(demande, maison)
    if resolution.statut == "introuvable":
        return plan.model_copy(update={"intention": "preciser", "cibles": [], "question": QUESTION_REFORMULER})
    if resolution.statut == "plusieurs":
        return plan.model_copy(update={"intention": "preciser", "cibles": [], "question": resolution.question})
    voulus = resolution.ids
    gardees = [c for c in plan.cibles if c.device_id in voulus]
    if not gardees and len(plan.cibles) == 1 and len(voulus) == 1:
        gardees = [plan.cibles[0].model_copy(update={"device_id": voulus[0]})]
    if not gardees:
        return plan.model_copy(update={"intention": "preciser", "cibles": [], "question": QUESTION_PRECISER})
    return plan.model_copy(update={"cibles": gardees})
