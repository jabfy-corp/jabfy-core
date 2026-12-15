"""Ordres « si … alors … » : le code lit l'état, compare et décide. Le modèle écrit la condition, jamais son verdict."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_agent_react  # noqa: E402
from test_agent_plan import cible, lancer, plan  # noqa: E402
from test_agent_react import POWER, SimulationContext, device  # noqa: E402

from app.agent.plan import Cible, Si, schema_plan, vers_plan  # noqa: E402
from app.agent.reponse import ReponseAgent  # noqa: E402

LAMPE_1 = "la lampe du salon"
PORTE = "la porte d'entrée"


def maison(porte="LOCKED", lampe_2="ON", temperature=19):
    lampe = device("lamp_1", "on_off_light", "salon", "switch", POWER, {"state": "OFF"})
    lampe["name"] = LAMPE_1
    autre = device("lamp_2", "on_off_light", "entree", "switch", POWER, {"state": lampe_2})
    autre["name"] = "la veilleuse"
    verrou = device("front_door", "door_lock", "entree", "lock",
                    [{"action": "unlock", "label": "unlock", "params": test_agent_react.NO_PARAMS}],
                    {"state": porte} if porte else {})
    verrou["name"] = PORTE
    thermostat = device("thermostat_salon", "thermostat", "salon", "climate", [],
                        {"temperature": temperature, "mode": "heat"} if temperature is not None else {})
    thermostat["name"] = "le thermostat du salon"
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "salon", "name": "Salon"},
                                                             {"id": "entree", "name": "Entrée"}]},
        "devices": [lampe, autre, verrou, thermostat]})


def si(device_id, comparaison, valeur=None):
    return Si(device_id=device_id, comparaison=comparaison, valeur=valeur)


def conditionnee(device_id, action, condition):
    return Cible(device_id=device_id, action=action, si=condition)


def jouer(monkeypatch, cibles, demande, **etat):
    run, state = lancer(monkeypatch, plan("commander", cibles), maison=lambda: maison(**etat), demande=demande)
    return run, state, ReponseAgent.model_validate(state["reponse"])


def test_condition_vraie_la_commande_part(monkeypatch):
    run, state, reponse = jouer(monkeypatch, [cible("front_door", "lire_etat"),
                                              conditionnee("lamp_1", "turn_on", si("front_door", "egal", "LOCKED"))],
                                f"Si {PORTE} est verrouillée, allume {LAMPE_1}")
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]
    assert reponse.statut == "fait"


def test_condition_fausse_aucune_commande_et_la_raison_est_dite(monkeypatch):
    run, state, reponse = jouer(monkeypatch, [cible("front_door", "lire_etat"),
                                              conditionnee("lamp_1", "turn_on", si("front_door", "egal", "UNLOCKED"))],
                                f"Si {PORTE} est déverrouillée, allume {LAMPE_1}")
    assert run.requests == [] and run.sent == []
    assert "Non tentée" in reponse.message and "verrouillée" in reponse.message
    assert reponse.appareils[-1].resultat == "non_tentee"
    assert "allumé" not in reponse.message


def test_deja_allumee_la_condition_n_est_pas_remplie(monkeypatch):
    run, state, reponse = jouer(monkeypatch, [cible("lamp_2", "lire_etat"),
                                              conditionnee("lamp_2", "turn_on", si("lamp_2", "egal", "OFF"))],
                                "Allume la veilleuse seulement si elle n'est pas déjà allumée")
    assert run.requests == [] and run.sent == []
    assert "Non tentée" in reponse.message and "allumée" in reponse.message


def test_nombre_vrai_la_commande_part(monkeypatch):
    run, state, reponse = jouer(monkeypatch, [cible("thermostat_salon", "lire_etat"),
                                              conditionnee("lamp_1", "turn_on", si("thermostat_salon", "inferieur", "22"))],
                                f"Si le thermostat indique moins de 22 °C, allume {LAMPE_1}")
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]


def test_nombre_faux_aucune_commande_et_la_mesure_est_dite(monkeypatch):
    run, state, reponse = jouer(monkeypatch, [cible("thermostat_salon", "lire_etat"),
                                              conditionnee("lamp_1", "turn_on", si("thermostat_salon", "inferieur", "15"))],
                                f"Si le thermostat indique moins de 15 °C, allume {LAMPE_1}")
    assert run.requests == [] and run.sent == []
    assert "Non tentée" in reponse.message and "19" in reponse.message


def test_condition_liee_a_une_etape_refusee_l_etape_est_sautee(monkeypatch):
    run, state, reponse = jouer(monkeypatch, [cible("front_door", "unlock"),
                                              conditionnee("lamp_1", "turn_on", si("front_door", "fait"))],
                                f"Déverrouille {PORTE} et si c'est fait, allume {LAMPE_1}")
    assert [r.command["action"] for r in run.requests] == ["unlock"] and run.sent == []
    assert "Non tentée" in reponse.message and LAMPE_1 in reponse.message
    assert reponse.statut == "refuse"


def test_condition_liee_a_une_etape_reussie_la_suite_part(monkeypatch):
    run, state, reponse = jouer(monkeypatch, [cible("lamp_2", "turn_on"),
                                              conditionnee("lamp_1", "turn_on", si("lamp_2", "fait"))],
                                f"Allume la veilleuse et si c'est fait, allume {LAMPE_1}", lampe_2="OFF")
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_2/set", "zigbee2mqtt/sim_maison_lamp_1/set"]
    assert reponse.statut == "fait"


@pytest.mark.parametrize("condition,etat", [
    (("front_door", "egal", "OPEN"), {}),
    (("front_door", "egal", "LOCKED"), {"porte": None}),
    (("thermostat_salon", "inferieur", "beaucoup"), {}),
    (("thermostat_salon", "inferieur", "22"), {"temperature": None}),
])
def test_condition_non_comparable_une_question_et_rien_d_envoye(monkeypatch, condition, etat):
    lecture = cible(condition[0], "lire_etat")
    run, state, reponse = jouer(monkeypatch, [lecture, conditionnee("lamp_1", "turn_on", si(*condition))],
                                f"Si c'est comme je dis, allume {LAMPE_1}", **etat)
    assert run.requests == [] and run.sent == []
    assert reponse.statut == "question" and reponse.question


def test_les_ordres_sans_condition_d_une_demande_conditionnee_partent(monkeypatch):
    run, state, reponse = jouer(monkeypatch, [cible("front_door", "lire_etat"), cible("lamp_2", "turn_off"),
                                              conditionnee("lamp_1", "turn_on", si("front_door", "egal", "UNLOCKED"))],
                                f"Éteins la veilleuse, et si {PORTE} est déverrouillée, allume {LAMPE_1}")
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_2/set"]
    assert "Non tentée" in reponse.message and "Fait" in reponse.message


def test_le_modele_n_ecrit_que_la_condition_le_schema_la_porte():
    Schema = schema_plan(["turn_on"])
    sortie = {"suite": "agir", "demande_comprise": "x", "constat": None, "question": None, "etapes": [
        {"device_id": "lamp_1", "action": "turn_on", "valeur": None, "unite": None, "attente_ms": 0,
         "si": {"device_id": "front_door", "comparaison": "egal", "valeur": "LOCKED"}}]}
    cibles = vers_plan(Schema.model_validate(sortie)).cibles
    assert cibles[0].si == si("front_door", "egal", "LOCKED")
    sortie["etapes"][0]["si"]["comparaison"] = "vrai"
    with pytest.raises(ValueError):
        Schema.model_validate(sortie)


def test_plan_ancien_format_sans_condition_est_inchange():
    Schema = schema_plan(["turn_on"])
    etape = {"device_id": "lamp_1", "action": "turn_on", "valeur": None, "unite": None, "attente_ms": 0}
    cibles = vers_plan(Schema.model_validate({"suite": "agir", "demande_comprise": "x", "etapes": [etape]})).cibles
    assert cibles[0].si is None


def test_une_commande_sans_condition_part_comme_avant(monkeypatch):
    run, state, reponse = jouer(monkeypatch, [cible("lamp_1", "turn_on")], f"Allume {LAMPE_1}")
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"] and reponse.statut == "fait"


@pytest.mark.parametrize("etat,valeur,attendu", [
    ({"state": "LOCK", "door_state": "closed"}, "LOCKED", True),
    ({"state": "LOCK", "door_state": "closed"}, "UNLOCKED", False),
    ({"state": "UNLOCK"}, "LOCKED", False),
])
def test_l_etat_reel_du_simulateur_lock_est_compris(etat, valeur, attendu):
    from app.agent.condition import evaluer
    assert (evaluer(si("front_door", "egal", valeur), etat, "la porte").resultat == "vrai") is attendu


@pytest.mark.parametrize("seuil,comparaison,attendu", [("22", "inferieur", "vrai"), ("15", "inferieur", "faux"),
                                                       ("15", "superieur", "vrai")])
def test_thermostat_reel_la_mesure_est_la_temperature_pas_la_consigne(seuil, comparaison, attendu):
    from app.agent.condition import evaluer
    etat = {"occupied_heating_setpoint": 19.0, "local_temperature": 19.5, "running_state": "idle", "system_mode": "heat"}
    assert evaluer(si("t", comparaison, seuil), etat, "le thermostat").resultat == attendu


def test_deux_mesures_sans_temperature_est_non_comparable():
    from app.agent.condition import evaluer
    assert evaluer(si("c", "inferieur", "30"), {"a": 1, "b": 2}, "le capteur").resultat == "question"
