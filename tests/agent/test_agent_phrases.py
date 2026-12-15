"""Une demande coupée par un point (« allume les lampes de la maison. ferme la porte d'entrée ») donne deux ordres :
le « entrée » de la deuxième phrase ne doit pas filtrer les lampes de la première."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_agent_plan import cible, plan  # noqa: E402

from app.agent.trouver import resoudre, trouver_appareil  # noqa: E402

MAISON = {
    "home": {"rooms": [{"id": "salon", "name": "Salon"}, {"id": "cuisine", "name": "Cuisine"},
                       {"id": "entree", "name": "Entrée"}]},
    "devices": [
        {"id": "salon_lamp", "name": "Lampe du salon", "type": "on_off_light", "room_id": "salon"},
        {"id": "kitchen_light", "name": "Éclairage cuisine", "type": "on_off_light", "room_id": "cuisine"},
        {"id": "front_door", "name": "Porte d'entrée", "type": "door_lock", "room_id": "entree"},
        {"id": "entree_lamp", "name": "Lampe de l'entrée", "type": "on_off_light", "room_id": "entree"},
        {"id": "thermostat", "name": "Thermostat", "type": "thermostat", "room_id": "salon"},
    ],
}
DEMANDE = "allume les lampes de la maison. ferme la porte d'entrée"
TOUS = ["salon_lamp", "kitchen_light", "entree_lamp", "front_door"]


def test_la_demande_de_joan_rend_les_lampes_et_la_porte():
    resolution = resoudre(DEMANDE, MAISON)
    assert resolution.statut == "un"
    assert {"salon_lamp", "kitchen_light", "front_door"} <= set(resolution.ids)


@pytest.mark.parametrize("sep", ["!", "?", " ! "])
def test_un_point_d_exclamation_ou_d_interrogation_coupe_aussi(sep):
    resolution = resoudre(f"allume les lampes de la maison{sep} ferme la porte d'entrée", MAISON)
    assert {"salon_lamp", "kitchen_light", "front_door"} <= set(resolution.ids)


def test_le_plan_du_modele_garde_ses_trois_cibles():
    cibles = [cible("salon_lamp", "turn_on"), cible("kitchen_light", "turn_on"), cible("front_door", "lock")]
    resultat = trouver_appareil(plan("commander", cibles), DEMANDE, MAISON)
    assert [c.device_id for c in resultat.cibles] == ["salon_lamp", "kitchen_light", "front_door"]


def test_sans_point_la_lampe_de_l_entree_reste_seule():
    resolution = resoudre("éteins la lampe de l'entrée", MAISON)
    assert resolution.ids == ["entree_lamp"]


def test_un_nombre_decimal_n_est_pas_coupe():
    assert resoudre("mets le thermostat à 21.5 degrés", MAISON).ids == ["thermostat"]


def test_une_cible_du_modele_retiree_par_le_filtre_est_dite():
    cibles = [cible("salon_lamp", "turn_on"), cible("front_door", "lock")]
    resultat = trouver_appareil(plan("commander", cibles), "ferme la porte d'entrée", MAISON)
    assert [c.device_id for c in resultat.cibles] == ["front_door"]
    assert resultat.ignores == ["Lampe du salon"]
