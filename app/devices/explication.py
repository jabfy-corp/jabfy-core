"""Explication de la fiche en français simple, écrite par le code (jamais par un modèle)."""

from app.devices.fiche import Fiche

COUPURES = ("turn_off", "toggle")
RAISONS = {
    "guard": "le guard de sécurité refuse toujours cette action",
    "habitante": "tu as choisi de ne jamais l'autoriser",
    "non_annoncee": "cet appareil ne l'annonce pas",
}
MESURES = {"power": "la puissance", "energy": "l'énergie"}
SUJETS = {"smart_plug": "Cette prise"}


def _liste(elements: list[str]) -> str:
    return elements[0] if len(elements) == 1 else ", ".join(elements[:-1]) + f" et {elements[-1]}"


def expliquer(fiche: Fiche, modele: str, refus: dict[str, str], ecartes: list[str]) -> str:
    objet = fiche.feature_of_interest
    lignes = [f"{fiche.title} ({modele})"]
    if fiche.properties:
        grandeurs = [f"{MESURES.get(nom, nom)}{f' en {p.unit}' if p.unit else ''}"
                     for nom, p in fiche.properties.items()]
        sujet = SUJETS.get(fiche.type, "Cet appareil")
        cible = f"mesure la consommation de {objet.possessif} {objet.name}" if objet and {"power", "energy"} & set(fiche.properties) \
            else "mesure"
        lignes.append(f"{sujet} {cible} : {_liste(grandeurs)}, en lecture seule.")
    rester_allume = bool(objet and objet.must_stay_on)
    for action, droit in fiche.actions.items():
        titre = droit.title or action
        mode = droit.rights.mode
        if mode == "autonome" and rester_allume and action in COUPURES:
            mode = "confirmer"
        if mode == "autonome":
            lignes.append(f"- {titre} : se fait sans te demander.")
        elif mode == "confirmer":
            raison = f"{objet.possessif} {objet.name} ne doit pas s'arrêter" if rester_allume and action in COUPURES \
                else "c'est ce que tu as choisi"
            lignes.append(f"- {titre} : te demandera confirmation, car {raison}.")
        else:
            lignes.append(f"- {titre} : ne sera jamais permis, parce que {RAISONS[refus.get(action, 'habitante')]}.")
    for action, cause in refus.items():
        if action not in fiche.actions:
            lignes.append(f"- {action} : ne sera jamais permis, parce que {RAISONS[cause]}.")
    lignes += [f"- Écarté du manuel : {e}, l'appareil ne rapporte pas cette mesure." for e in ecartes]
    return "\n".join(lignes)
