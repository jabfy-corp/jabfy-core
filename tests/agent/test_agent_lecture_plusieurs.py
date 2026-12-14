import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from langchain_core.messages import AIMessage  # noqa: E402
from test_agent_plan import cible, lancer, plan  # noqa: E402

from app.agent.reponse import ReponseAgent  # noqa: E402
from app.schemas.simulation import SimulationContext  # noqa: E402
from bench.agent.maison import POWER, device  # noqa: E402


def maison_salon(capteur=True, deux_thermostats=False, sans_mesure=False):
    appareils = [
        device("lamp_1", "on_off_light", "salon", "Salon", "switch", POWER, {"state": "OFF"}),
        device("lamp_2", "on_off_light", "salon", "Salon", "switch", POWER, {"state": "ON"}),
        device("salon_thermostat", "thermostat", "salon", "Salon", "climate", [],
               {"occupied_heating_setpoint": 21.0, "local_temperature": 19.5}),
    ]
    appareils[2]["name"] = "Thermostat salon"
    if capteur:
        appareils.append(device("salon_temp", "temperature_sensor", "salon", "Salon", "sensor", [],
                                {"temperature": 21.6, "humidity": 48.6}))
        appareils[-1]["name"] = "Température salon"
    if deux_thermostats:
        appareils.append(device("salon_thermostat_2", "thermostat", "salon", "Salon", "climate", [],
                                {"occupied_heating_setpoint": 20.0, "local_temperature": 18.0}))
        appareils[-1]["name"] = "Thermostat d'appoint salon"
    if sans_mesure:
        for appareil in appareils:
            appareil["state"].pop("local_temperature", None)
    return lambda: SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "salon", "name": "Salon"}]},
        "devices": appareils})


def lire(monkeypatch, demande, maison, cibles=None, intention="lire"):
    cibles = cibles or [cible("salon_thermostat", "lire_etat")]
    run, state = lancer(monkeypatch, plan(intention, cibles), maison=maison, demande=demande,
                        reponses=[AIMessage(content="Fait.")])
    return run, state, ReponseAgent.model_validate(state["reponse"])


def test_lecture_avec_capteur_et_thermostat_lit_le_capteur_dedie(monkeypatch):
    run, state, reponse = lire(monkeypatch, "quelle temperature fait il dans le salon", maison_salon())
    assert run.requests == [] and reponse.statut == "info" and reponse.question is None
    assert [a.device_id for a in reponse.appareils] == ["salon_temp"]
    assert "21.6" in reponse.message and "température salon" in reponse.message.lower()


def test_lecture_sans_capteur_dedie_lit_tous_les_candidats_et_les_nomme(monkeypatch):
    run, state, reponse = lire(monkeypatch, "quelle temperature fait il dans le salon",
                               maison_salon(capteur=False, deux_thermostats=True))
    assert run.requests == [] and reponse.statut == "info" and reponse.question is None
    assert {a.device_id for a in reponse.appareils} == {"salon_thermostat", "salon_thermostat_2"}
    assert "19.5" in reponse.message and "18" in reponse.message and "thermostat salon" in reponse.message.lower()


def test_lecture_dont_aucun_candidat_n_a_la_mesure_demande_toujours_de_preciser(monkeypatch):
    run, state, reponse = lire(monkeypatch, "quelle temperature fait il dans le salon",
                               maison_salon(capteur=False, deux_thermostats=True, sans_mesure=True))
    assert run.requests == [] and reponse.statut == "question"


def test_une_commande_ambigue_demande_toujours(monkeypatch):
    run, state, reponse = lire(monkeypatch, "mets le salon a 20 degres", maison_salon(),
                               [cible("salon_thermostat", "set_temperature", 20, "°C")], "commander")
    assert run.requests == [] and reponse.statut == "question"
