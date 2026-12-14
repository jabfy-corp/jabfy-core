"""Dialogue de création d'une fiche. Le code pose les questions et décide ; le manuel n'apporte que des
capacités, jamais un droit ni le « branché sur » (donnés par l'habitante)."""

import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Protocol

from jabfy_guard.risk import classify_risk

from app.devices.essai import ACTION_ESSAI, essayer
from app.devices.fiche import Essai, Fiche, ObjetMesure, _refuser_alias_en_double, charger_fiches
from app.devices.manuel import UNITE_FICHE, VALEUR_MAX, Extraction, convertir

CONTEXTE = "https://www.w3.org/2022/wot/td/v1.1"
COUPURES = ("turn_off", "toggle")
DROITS = (("autonome", "sans te demander"), ("confirmer", "en te demandant"), ("jamais", "jamais"))
GENRES = (("computer", "un ordinateur"), ("light", "une lampe"), ("appliance", "un appareil ménager"),
          ("other", "autre chose"))
TITRES_ACTIONS = {"turn_on": "Allumer", "turn_off": "Éteindre", "toggle": "Basculer",
                  "set_brightness": "Régler la luminosité", "set_color": "Changer la couleur"}
TITRES_MESURES = {"power": "Puissance", "energy": "Énergie"}
IDENTIFIANT_FICHE = re.compile(r"^[a-z0-9_]+$")


class ChoixInvalide(ValueError):
    """Réponse hors de la liste proposée."""


class Habitant(Protocol):
    def dire(self, texte: str) -> None: ...
    def texte(self, cle: str, question: str, defaut: str = "") -> str: ...
    def choisir(self, cle: str, question: str, options: list[tuple[str, str]], defaut: str | None = None) -> str: ...
    def oui_non(self, cle: str, question: str, defaut: bool | None = True) -> bool | None: ...


@dataclass
class Resultat:
    fiche: Fiche | None
    modele: str = ""
    refus: dict[str, str] = field(default_factory=dict)
    ecartes: list[str] = field(default_factory=list)
    signalements: list[str] = field(default_factory=list)


def _mots(texte: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", texte.lower()))


def _liste(texte: str) -> list[str]:
    return [m.strip() for m in texte.split(",") if m.strip()]


ESSAIS = 3


def _choisir(habitant, cle, question, options, defaut=None) -> str:
    """Une faute de frappe repose la question ; après ESSAIS réponses hors liste, la création s'arrête."""
    for _ in range(ESSAIS):
        reponse = habitant.choisir(cle, question, options, defaut)
        if reponse in {valeur for valeur, _ in options}:
            return reponse
        habitant.dire(f"« {reponse} » n'est pas dans la liste proposée, choisis l'une des réponses numérotées.")
    raise ChoixInvalide(f"« {reponse} » n'est pas dans la liste proposée.")


def _oui_non(habitant, cle, question) -> bool:
    """Pas de réponse par défaut : la question est reposée tant qu'il n'y a ni oui ni non."""
    for _ in range(5):
        reponse = habitant.oui_non(cle, question, None)
        if isinstance(reponse, bool):
            return reponse
        habitant.dire("Réponds par oui ou non.")
    raise ChoixInvalide("Pas de réponse par oui ou non.")


def creer(inventaire, existantes: list[Fiche], habitant: Habitant, extraction: Extraction | None,
          aujourdhui: date | None = None) -> Resultat:
    modele = habitant.texte("modele", "Modèle exact, lu sur l'étiquette ?").strip()
    if not modele:
        raise ChoixInvalide("Le modèle est obligatoire.")
    deja = {f.id for f in existantes}
    libres = [d for d in inventaire.devices if d.bus is not None and d.id not in deja]
    appareil_id = _choisir(habitant, "appareil", "Quel appareil de la maison ?", [(d.id, d.name) for d in libres])
    appareil = next(d for d in libres if d.id == appareil_id)
    domaine = appareil.bus.domain
    annonces = {a.action: a.label for a in appareil.actions}
    resultat = Resultat(fiche=None, modele=modele)

    if extraction and extraction.modele and not (_mots(extraction.modele) <= _mots(modele)
                                                 or _mots(modele) <= _mots(extraction.modele)):
        resultat.signalements.append(
            f"Le manuel parle du modèle {extraction.modele}, pas du {modele} : "
            "seules les capacités que l'appareil annonce vraiment sont gardées.")
    resultat.signalements += [f"Manuel : {m}" for m in extraction.ignore] if extraction else []

    sources: dict[str, str] = {}
    dans_manuel = set(extraction.actions) if extraction else set()
    for action in sorted(dans_manuel - set(annonces)):
        resultat.refus[action] = "non_annoncee"
        resultat.signalements.append(f"{action} : jamais possible, le manuel la décrit mais l'appareil ne l'annonce pas.")
    for action in annonces:
        if classify_risk(action, domaine) == "critical":
            resultat.refus[action] = "guard"
            resultat.signalements.append(
                f"{action} : jamais possible, le guard la refuse toujours (risque critique ou action inconnue de lui).")
        sources[f"actions.{action}"] = "manuel" if action in dans_manuel else "appareil"

    proprietes = _mesures(appareil, extraction, resultat, sources)
    if resultat.signalements:
        habitant.dire("À savoir avant de continuer :\n" + "\n".join(f"- {s}" for s in resultat.signalements))

    objet = None
    if habitant.oui_non("branche", "Y a-t-il quelque chose de branché sur cet appareil ?", False):
        nom = habitant.texte("objet", "Comment l'appelles-tu (ex. PC) ?").strip()
        if not nom:
            raise ChoixInvalide("Le nom de l'objet branché est obligatoire.")
        alias_objet = _liste(habitant.texte("objet_alias", "Autres noms pour lui, séparés par des virgules ?"))
        genre = _choisir(habitant, "genre", "De quel genre d'objet s'agit-il ?", list(GENRES), "other")
        possessif = _choisir(habitant, "possessif", "Dis-tu « ton » ou « ta » pour lui ?", [("ton", "ton"), ("ta", "ta")])
        reste = _oui_non(habitant, "doit_rester_allume", f"Faut-il que {possessif} {nom} reste toujours en marche ?")
        objet = ObjetMesure(name=nom, aliases=alias_objet, kind=genre, possessif=possessif, mustStayOn=reste,
                            since=aujourdhui or date.today())
        sources["featureOfInterest"] = "habitant"
    description = habitant.texte("usage", "À quoi sert cet appareil, en une phrase (facultatif) ?").strip()
    if description:
        sources["description"] = "habitant"
    alias = _liste(habitant.texte("alias", "Comment appelles-tu cet appareil (séparés par des virgules) ?"))
    if alias:
        sources["aliases"] = "habitant"

    actions = {}
    for action, label in annonces.items():
        titre = TITRES_ACTIONS.get(action, label)
        if resultat.refus.get(action) == "guard":
            mode = "jamais"
        else:
            propose = "confirmer" if action in COUPURES and objet and objet.must_stay_on else \
                ("jamais" if action in resultat.refus else "autonome")
            mode = _choisir(habitant, f"droit.{action}", f"{titre} : l'agent peut le faire…", list(DROITS), propose)
            sources[f"actions.{action}.rights"] = "habitant"
            if mode == "jamais":
                resultat.refus[action] = "habitante"
        actions[action] = {"title": titre, "rights": {"mode": mode}}

    fiche = Fiche.model_validate({
        "@context": CONTEXTE, "id": appareil.id, "title": appareil.name, "@type": appareil.type, "aliases": alias, "description": description or None,
        "properties": {nom: p for nom, p in proprietes.items()}, "actions": actions, "sources": sources,
        **({"featureOfInterest": objet.model_dump(by_alias=True)} if objet else {})})
    _refuser_alias_en_double([*existantes, fiche])
    habitant.dire("Récapitulatif :\n" + "\n".join(
        [f"- appareil : {fiche.title} ({modele})", *(f"- {a.title} : {a.rights.mode}" for a in fiche.actions.values())]))
    if habitant.oui_non("valider", "Créer cette fiche en brouillon ?", True):
        resultat.fiche = fiche
    return resultat


def _mesures(appareil, extraction, resultat, sources) -> dict:
    sur_appareil = [cle for cle in appareil.state if cle in UNITE_FICHE]
    confirmees = set()
    for mesure in extraction.mesures if extraction else []:
        if mesure.nom not in sur_appareil:
            resultat.ecartes.append(f"{mesure.nom} ({mesure.unite})")
            resultat.signalements.append(
                f"Mesure {mesure.nom} annoncée par le manuel mais absente de l'appareil : écartée.")
            continue
        convertie = None if mesure.exemple is None else convertir(mesure.nom, mesure.exemple, mesure.unite)
        if convertir(mesure.nom, 1, mesure.unite) is None:
            resultat.signalements.append(
                f"Mesure {mesure.nom} : unité « {mesure.unite} » inconnue, on garde celle de l'appareil.")
        elif convertie is not None and not 0 <= convertie <= VALEUR_MAX[mesure.nom]:
            resultat.signalements.append(
                f"Mesure {mesure.nom} : ordre de grandeur douteux ({mesure.exemple:g} {mesure.unite} "
                f"= {convertie:g} {UNITE_FICHE[mesure.nom]}), on garde l'unité de l'appareil.")
        else:
            confirmees.add(mesure.nom)
    proprietes = {}
    for nom in sur_appareil:
        proprietes[nom] = {"title": TITRES_MESURES.get(nom, nom), "type": "number", "unit": UNITE_FICHE[nom],
                           "readOnly": True}
        sources[f"properties.{nom}"] = "manuel" if nom in confirmees else "appareil"
    return proprietes


def _json(fiche: Fiche) -> str:
    return json.dumps(fiche.model_dump(by_alias=True, mode="json", exclude_none=True),
                      ensure_ascii=False, indent=2) + "\n"


def _ecrire_atomique(chemin: Path, contenu: str) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    descripteur, tmp = tempfile.mkstemp(dir=chemin.parent, suffix=".tmp")
    try:
        with os.fdopen(descripteur, "w", encoding="utf-8") as sortie:
            sortie.write(contenu)
            sortie.flush()
            os.fsync(sortie.fileno())
        os.replace(tmp, chemin)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def ecrire_brouillon(fiche: Fiche, dossier: Path) -> Path:
    """Un brouillon est écrit dans `brouillons/`, que le guard ne lit pas : il ne règle rien tant qu'il n'est pas activé."""
    if not IDENTIFIANT_FICHE.match(fiche.id):
        raise ValueError("identifiant de fiche invalide")
    contenu = _json(Fiche.model_validate(json.loads(_json(fiche))))
    chemin = Path(dossier) / "brouillons" / f"{fiche.id}.json"
    _ecrire_atomique(chemin, contenu)
    return chemin


def activer(fiche_id: str, dossier: Path, contexte, habitant: Habitant, envoyer,
            aujourdhui: date | None = None) -> Path | None:
    """Essai réel puis activation : le guard laisse passer la commande « allumer » vers l'appareil, l'habitant dit
    si elle s'est allumée ; seulement après un « oui », la fiche (avec son essai) rejoint le dossier lu par le guard.
    Rend None si l'habitant répond « non » : le brouillon reste en place."""
    if not IDENTIFIANT_FICHE.match(fiche_id):
        raise ValueError("identifiant de fiche invalide")
    dossier = Path(dossier)
    brouillon = dossier / "brouillons" / f"{fiche_id}.json"
    fiche = Fiche.model_validate(json.loads(brouillon.read_text(encoding="utf-8")))
    cible = dossier / f"{fiche_id}.json"
    if cible.exists():
        raise FileExistsError(f"{cible.name} existe déjà")
    actives = charger_fiches(dossier)
    _refuser_alias_en_double([*actives, fiche])
    if not any(d.id == fiche.id and d.bus is not None for d in contexte.devices):
        raise ValueError("L'appareil n'existe plus dans la maison : rien n'a été activé.")
    raison = essayer(fiche, contexte, actives, envoyer)
    if raison:
        raise ValueError(f"Essai impossible : {raison}. Rien n'a été activé.")
    if not _oui_non(habitant, "essai", "S'est-elle allumée ?"):
        return None
    fiche = fiche.model_copy(update={"essai": Essai(action=ACTION_ESSAI, oui=True, date=aujourdhui or date.today())})
    _ecrire_atomique(brouillon, _json(fiche))
    os.replace(brouillon, cible)
    return cible
