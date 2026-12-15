"""Trouver l'appareil : du code, aucun modèle. Les mots de la demande sont comparés aux appareils de l'inventaire
(identifiant, type, pièce, nom) ; le plan du modèle est vérifié ou corrigé avec ce résultat."""
import re
import unicodedata
from typing import NamedTuple

from app.agent.inventaire import MOTS_FAIBLES, MOTS_GENERIQUES, TYPES, nom_court, nom_depuis_identifiant, noms_appareils, types_du_mot
from app.agent.morceaux import PHRASES, ordre
from app.agent.plan import ACTION_LECTURE, MESSAGE_INTROUVABLE, QUESTION_PRECISER, QUESTION_REFORMULER, Cible, Plan
from app.agent.reponse import _retenues

ARTICLES = {"le", "la", "les", "l", "un", "une"}
LOCATIFS = {"du", "des", "dans", "au", "aux", "sur", "d"}
LOCATIFS_AVEC_ARTICLE = {"de", "a"}
NEUTRES = {"maison", "piece", "niveau", "pourcent", "pourcentage", "pour", "cent", "degre", "degres", "etat"}
SEPARATEURS = re.compile(r"[,;]|\b(?:et|puis|ensuite)\b")
MOTS_NOM_MAX = 6
PLURIELS = {"tous", "toutes", "deux", "trois", "quatre"}
CLITIQUES = re.compile(r"-(?:la|le|les|l|moi|lui|y|toi)\b")
MOT_FAUTE_MIN = 5


def _segments(demande: str) -> list[str]:
    """The request cut into sentences first (« allume les lampes. ferme la porte d'entrée »), then on the separators."""
    return [s for phrase in PHRASES.split(demande.lower()) for s in SEPARATEURS.split(phrase) if s and s.strip()]


class Resolution(NamedTuple):
    """`remarques`: segments that name only something unknown, beside a segment that found the device
    (« je mate un film »); the model's plan says whether they were an order.
    `absents`: segments that name a device the house does not have; `ids` then keeps what the other segments found."""
    statut: str
    ids: list[str]
    question: str | None = None
    remarques: tuple[str, ...] = ()
    absents: tuple[str, ...] = ()


def normaliser(texte: str) -> list[str]:
    """Lower case, no accents, apostrophes as spaces, simple plural removed: « Lumières » -> « lumiere »."""
    sans_accent = "".join(c for c in unicodedata.normalize("NFKD", texte.lower()) if not unicodedata.combining(c))
    mots = re.findall(r"\w+", sans_accent.replace("'", " ").replace("’", " "))
    return [mot[:-1] if len(mot) > 3 and mot.endswith("s") and not mot.startswith("lamp_") else mot
            for mot in mots]


def _distance(a: str, b: str) -> int:
    """Edit distance with swapped neighbours counted as one change."""
    lignes = [list(range(len(b) + 1))]
    for i, ca in enumerate(a, 1):
        ligne = [i]
        for j, cb in enumerate(b, 1):
            cout = min(lignes[-1][j] + 1, ligne[j - 1] + 1, lignes[-1][j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cout = min(cout, lignes[-2][j - 2] + 1)
            ligne.append(cout)
        lignes.append(ligne)
    return lignes[-1][-1]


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
        self.specifiques = {d["id"]: (_mots_courts(self._nom_base(d)) | self._mots_alias(d)) - tous_pieces
                            - set(self.mots_types) - set(MOTS_FAIBLES) for d in self.appareils}
        self.types_de = {d["id"]: self._types_de(d) for d in self.appareils}
        self.identifiants = {d["id"]: normaliser(d["id"])[0] for d in self.appareils}
        self.generiques = set(MOTS_GENERIQUES)
        self.connus = (set(self.mots_types) | set(MOTS_FAIBLES) | tous_pieces | NEUTRES | self.generiques
                       | set(self.identifiants.values()) | set().union(*self.specifiques.values(), set()))

    @staticmethod
    def _mots_alias(device: dict) -> set[str]:
        return set().union(*(_mots_courts(alias) for alias in device.get("alias") or []), set())

    @staticmethod
    def _nom_base(device: dict) -> str:
        nom = nom_court(device.get("name") or "")
        return nom if nom and nom != device["id"] else nom_depuis_identifiant(device)

    @staticmethod
    def _types_de(device: dict) -> set[str]:
        """The device's own type, unless its id starts with another kind of object (« prise_cafe » typed as a lamp)."""
        if nom_court(device.get("name") or "") not in ("", device["id"]):
            return {device["type"]}
        tete = types_du_mot(normaliser(device["id"].split("_")[0])[0]) if device["id"] else set()
        return {device["type"]} if not tete or device["type"] in tete else tete

    def corriger(self, mots: list[str]) -> list[str]:
        """Unknown words close to a known word (one typo) become that word: « lanpe » -> « lampe »."""
        connus = (self.connus - set(self.identifiants.values())) | set(self.mots_types)
        proches = {m for m in connus if len(m) >= MOT_FAUTE_MIN}
        corriges = []
        for mot in mots:
            if mot in self.connus or len(mot) < MOT_FAUTE_MIN or mot.isdigit() or "_" in mot:
                corriges.append(mot)
                continue
            voisins = sorted(m for m in proches if abs(len(m) - len(mot)) <= 1 and _distance(mot, m) == 1)
            corriges.append(voisins[0] if voisins else mot)
        return corriges


def _qualificatifs_inconnus(mots: list[str], connus: set[str]) -> bool:
    """True when a place or object named after « du », « de la », « dans le »... is unknown to the inventory."""
    for i, mot in enumerate(mots):
        if mot in LOCATIFS or (mot in LOCATIFS_AVEC_ARTICLE and i + 1 < len(mots) and mots[i + 1] in ARTICLES):
            suivants = [m for m in mots[i + 1:] if m not in ARTICLES]
            if suivants and not suivants[0].isdigit() and suivants[0] not in connus:
                return True
    return False


def _objet_inconnu(mots: list[str], connus: set[str]) -> bool:
    """True when the word right after an article (« le ventilateur ») is unknown to the inventory."""
    return any(mot in ARTICLES and i + 1 < len(mots) and mots[i + 1] not in ARTICLES | LOCATIFS | connus
               and not mots[i + 1].isdigit() and mots[i + 1] not in PLURIELS for i, mot in enumerate(mots))


def _candidats(mots: list[str], index: Index, types_herites: set[str]) -> tuple[list[str], set[str]]:
    mentionnes = [d["id"] for d in index.appareils if index.identifiants[d["id"]] in mots]
    if mentionnes:
        return mentionnes, set()
    forts = {t for mot in mots for t in index.mots_types.get(mot, ())}
    if not forts and set(mots) & index.generiques:
        forts = set(TYPES)
    faibles = {t for mot in mots for t in MOTS_FAIBLES.get(mot, ())}
    types = forts or faibles
    pieces = {i for i, noms in index.pieces.items() if noms & set(mots)}
    specifiques = set(mots) & set().union(*index.specifiques.values(), set())
    if not (types or pieces or specifiques):
        return [], set()
    if not types and not forts:
        types = types_herites
    if _qualificatifs_inconnus(mots, index.connus) or (_objet_inconnu(mots, index.connus) and not specifiques):
        return [], types
    trouves = [d["id"] for d in index.appareils
               if (not types or index.types_de[d["id"]] & types) and (not pieces or d["room_id"] in pieces)
               and (not specifiques or index.specifiques[d["id"]] & specifiques)]
    return trouves, types


def resoudre(demande: str, maison: dict, fil: list[str] = ()) -> Resolution:
    """`fil`: devices the previous turns of the conversation settled on; among several candidates, the only one
    in it is the one meant (« la lampe » right after the salon lamp was chosen)."""
    index = Index(maison)
    segments = _segments(demande)
    ids: list[str] = []
    remarques: list[str] = []
    absents: list[str] = []
    types: set[str] = set()
    pluriel_precedent = False
    for segment in segments:
        mots = index.corriger(normaliser(CLITIQUES.sub("", segment)))
        trouves, types_segment = _candidats(mots, index, types)
        pluriel = _pluriel(segment, index) or (pluriel_precedent and not _types_cites(mots, index))
        pluriel_precedent = pluriel
        if not trouves and types_segment == set() and not _a_un_signal(mots, index):
            continue
        if not trouves and not set(mots) & (index.connus - NEUTRES):
            remarques.append(segment.strip())
            continue
        if not trouves:
            absents.append(segment.strip())
            continue
        types = types_segment or types
        if len(trouves) > 1 and not pluriel and len(du_fil := [i for i in trouves if i in fil]) == 1:
            trouves = du_fil
        if len(trouves) > 1 and not pluriel:
            if absents:
                return Resolution("introuvable", [])
            noms = [index.noms[i] for i in trouves]
            return Resolution("plusieurs", trouves, "Quel appareil voulez-vous dire : "
                              + ", ".join(noms[:-1]) + f" ou {noms[-1]} ?")
        ids += [i for i in trouves if i not in ids]
    if absents:
        return Resolution("introuvable", ids, absents=tuple(absents))
    return Resolution("un", ids, remarques=tuple(remarques)) if ids else Resolution("introuvable", [])


def sans_appareil(demande: str, maison: dict) -> bool:
    """True when no word of the request points at a device (« oui », « d'accord ») : a reply to a question."""
    index = Index(maison)
    return not any(_a_un_signal(index.corriger(normaliser(CLITIQUES.sub("", s))), index)
                   for s in _segments(demande))


def _types_cites(mots: list[str], index: Index) -> bool:
    return bool(set(mots) & (set(index.mots_types) | index.generiques))


def _pluriel(segment: str, index: Index) -> bool:
    """The habitant means all of them: « les deux lampes », « toutes les lampes », « quels appareils »."""
    sans_accent = "".join(c for c in unicodedata.normalize("NFKD", segment.lower()) if not unicodedata.combining(c))
    for mot in re.findall(r"\w+", sans_accent):
        if mot in PLURIELS:
            return True
        if len(mot) > 3 and mot.endswith("s") and index.corriger([mot[:-1]])[0] in set(index.mots_types) | index.generiques:
            return True
    return False


def _a_un_signal(mots: list[str], index: Index) -> bool:
    return (bool(set(mots) & (index.connus - NEUTRES)) or _qualificatifs_inconnus(mots, index.connus)
            or _objet_inconnu(mots, index.connus))


def _lecture(plan: Plan) -> bool:
    return plan.intention == "lire" or (plan.intention == "commander" and bool(plan.cibles)
                                        and all(c.action == ACTION_LECTURE for c in plan.cibles))


def _a_lire(ids: list[str], demande: str, maison: dict) -> list[str]:
    """Among the devices that fit a reading, those that hold the quantity asked; a dedicated sensor wins over
    a device that only reports it on the side. Empty when none holds it."""
    retenues = _retenues(demande)
    appareils = {d["id"]: d for d in maison["devices"]}
    porteurs = [i for i in ids if retenues is None or retenues & set(appareils[i].get("state") or {})]
    capteurs = [i for i in porteurs if appareils[i]["type"].endswith("_sensor")]
    return capteurs or porteurs


def _recuperes(retirees: list[Cible], gardees: list[Cible], demande: str, index: Index) -> list[Cible]:
    """Two orders glued without a separator (« allume les lampes de la maison ferme la porte ») make the whole
    sentence one segment that finds only one kind of device. The model's other targets are given back when
    the words left once the kept devices' own words are taken out still point at them."""
    gardes = {c.device_id for c in gardees}
    propres = set().union(*(index.specifiques[i] | {index.identifiants[i]} for i in gardes), set())
    propres |= {m for m, types in index.mots_types.items() if types & set().union(*(index.types_de[i] for i in gardes))}
    pieces = {d["room_id"] for d in index.appareils if d["id"] in gardes}
    propres |= set().union(*(index.pieces.get(r, set()) for r in pieces), set())
    reste = [m for m in index.corriger(normaliser(CLITIQUES.sub("", demande))) if m not in propres]
    trouves, _ = _candidats(reste, index, set())
    return [c for c in retirees if c.device_id in trouves]


def trouver_appareil(plan: Plan, demande: str, maison: dict, fil: list[str] = ()) -> Plan:
    """Check the model's plan against the request: not found -> the model's own question, else reformulate;
    several -> ask; one -> keep or fix. A remark that is an order (« ouvre la fenêtre ») is kept in `ignores`:
    nothing handles it, the answer says so."""
    if plan.intention not in ("commander", "lire"):
        return plan
    resolution = resoudre(demande, maison, fil)
    connus = Index(maison).connus
    if resolution.statut == "introuvable" and resolution.ids and plan.cibles \
            and {c.device_id for c in plan.cibles} <= set(resolution.ids) \
            and all(ordre(a, connus) for a in resolution.absents):
        resolution = Resolution("un", resolution.ids, remarques=resolution.absents)
    if resolution.statut == "introuvable":
        return plan.model_copy(update={"intention": "preciser", "cibles": [],
                                       "question": plan.question or QUESTION_REFORMULER})
    if resolution.statut == "plusieurs" and _lecture(plan) and (lus := _a_lire(resolution.ids, demande, maison)):
        cibles = [Cible(device_id=i, action=ACTION_LECTURE) for i in lus]
        return plan.model_copy(update={"intention": "lire", "cibles": cibles, "question": None})
    if resolution.statut == "plusieurs":
        return plan.model_copy(update={"intention": "preciser", "cibles": [], "question": resolution.question})
    voulus = resolution.ids
    if resolution.remarques and {c.device_id for c in plan.cibles} - set(voulus):
        return plan.model_copy(update={"intention": "preciser", "cibles": [],
                                       "question": plan.question or QUESTION_REFORMULER})
    gardees = [c for c in plan.cibles if c.device_id in voulus]
    retirees = [c for c in plan.cibles if c.device_id not in voulus] if gardees else []
    if gardees and retirees and len(_segments(demande)) == 1:
        rendues = _recuperes(retirees, gardees, demande, Index(maison))
        gardees = [c for c in plan.cibles if c in gardees or c in rendues]
        retirees = [c for c in retirees if c not in rendues]
    if not gardees and len(plan.cibles) == 1 and len(voulus) == 1:
        gardees = [plan.cibles[0].model_copy(update={"device_id": voulus[0]})]
    if not gardees:
        return plan.model_copy(update={"intention": "preciser", "cibles": [], "question": QUESTION_PRECISER})
    ignores = [r for r in resolution.remarques if ordre(r, connus)]
    ignores += [noms[c.device_id] for c in retirees if c.device_id in (noms := Index(maison).noms)]
    return plan.model_copy(update={"cibles": gardees, "ignores": ignores})
