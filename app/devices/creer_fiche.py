"""Commande de création d'une fiche : python -m app.devices.creer_fiche --inventaire maison.json --manuel URL|FICHIER"""

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

from app.devices.creation import activer, creer, ecrire_brouillon
from app.devices.explication import expliquer
from app.devices.fiche import DOSSIER_FICHES, charger_fiches
from app.devices.manuel import (chercher_manuel, extraire_par_agentos, lire_manuel, valider_extraction)
from app.schemas.simulation import SimulationContext


class Terminal:
    def __init__(self, entree=None, sortie=print):
        self.entree, self.sortie = entree or self._lire, sortie

    @staticmethod
    def _lire(invite):
        reponse = input(invite)
        if not sys.stdin.isatty():
            print(reponse)
        return reponse

    def dire(self, texte):
        self.sortie(texte)

    def texte(self, cle, question, defaut=""):
        return self.entree(f"{question} ").strip() or defaut

    def choisir(self, cle, question, options, defaut=None):
        self.sortie(question)
        for i, (valeur, libelle) in enumerate(options, 1):
            self.sortie(f"  {i}. {libelle}" + (" (proposé)" if valeur == defaut else ""))
        reponse = self.entree("Ton choix (numéro) : ").strip()
        if not reponse and defaut is not None:
            return defaut
        return options[int(reponse) - 1][0] if reponse.isdigit() and 1 <= int(reponse) <= len(options) else reponse

    def oui_non(self, cle, question, defaut=True):
        indice = "o/n" if defaut is None else ("O/n" if defaut else "o/N")
        while True:
            reponse = self.entree(f"{question} [{indice}] ").strip().lower()
            if not reponse and defaut is not None:
                return defaut
            if reponse.startswith(("o", "y")):
                return True
            if reponse.startswith("n"):
                return False
            self.sortie("Réponds par oui ou non.")


def _inventaire(args) -> SimulationContext:
    if args.inventaire:
        return SimulationContext.model_validate(json.loads(Path(args.inventaire).read_text(encoding="utf-8")))
    reponse = httpx.get(f"{args.simulateur}/api/ai/context", timeout=10.0)
    reponse.raise_for_status()
    return SimulationContext.model_validate(reponse.json())


def _envoyer_mqtt(cible, charge):
    broker = os.getenv("JABFY_MQTT_BROKER", "").strip()
    if not broker:
        raise ConnectionError("JABFY_MQTT_BROKER n'est pas défini : impossible d'envoyer la commande d'essai.")
    from paho.mqtt import publish
    hote, _, port = broker.rpartition(":")
    corps = charge if isinstance(charge, (str, bytes)) else json.dumps(charge)
    publish.single(cible, corps, qos=1, hostname=hote or broker, port=int(port or 1883))


def _extraction(args, terminal):
    source = args.manuel
    if not source and args.chercher:
        modele = terminal.texte("modele_recherche", "Modèle à chercher ?")
        propositions = chercher_manuel(modele)
        if propositions:
            source = terminal.choisir("manuel", "Quel manuel lire ?", [(url, titre) for titre, url in propositions])
    if not source:
        return None
    brut = extraire_par_agentos(lire_manuel(source))
    if args.brut:
        terminal.dire(f"Sortie brute du modèle : {json.dumps(brut, ensure_ascii=False)}")
    return valider_extraction(brut)


def main(argv=None, terminal=None, envoyer=None) -> int:
    lecteur = argparse.ArgumentParser(description=__doc__)
    lecteur.add_argument("--inventaire", help="fichier JSON de l'inventaire de la maison")
    lecteur.add_argument("--simulateur", default="http://127.0.0.1:8080")
    lecteur.add_argument("--manuel", help="adresse https ou fichier du manuel")
    lecteur.add_argument("--chercher", action="store_true", help="propose des manuels trouvés par la recherche locale")
    lecteur.add_argument("--brut", action="store_true", help="affiche la sortie brute du modèle")
    lecteur.add_argument("--dossier", type=Path, default=DOSSIER_FICHES)
    lecteur.add_argument("--activer", metavar="ID", help="place un brouillon validé dans le dossier lu par le guard")
    args = lecteur.parse_args(argv)
    terminal = terminal or Terminal()
    if args.activer:
        try:
            chemin = activer(args.activer, args.dossier, _inventaire(args), terminal, envoyer or _envoyer_mqtt)
        except (ValueError, FileExistsError, ConnectionError) as erreur:
            terminal.dire(str(erreur))
            return 1
        if chemin is None:
            terminal.dire("Fiche non activée : le brouillon est gardé, rien ne change pour le guard.")
            return 1
        terminal.dire(f"Fiche activée : {chemin}")
        return 0
    resultat = creer(_inventaire(args), charger_fiches(args.dossier), terminal, _extraction(args, terminal))
    if resultat.fiche is None:
        terminal.dire("Rien n'a été écrit.")
        return 1
    chemin = ecrire_brouillon(resultat.fiche, args.dossier)
    terminal.dire(f"Brouillon écrit : {chemin}\n")
    terminal.dire(expliquer(resultat.fiche, resultat.modele, resultat.refus, resultat.ecartes))
    terminal.dire(f"\nIl ne règle rien tant que tu ne l'as pas activé : --activer {resultat.fiche.id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
