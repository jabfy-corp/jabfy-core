import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from langchain_core.messages import AIMessage  # noqa: E402
from test_agent_plan import cible, lancer, plan  # noqa: E402

from app.agent.inventaire import resume_maison  # noqa: E402
from app.agent.reponse import ReponseAgent, SortieModele  # noqa: E402
from bench.agent.maison import maison as maison_banc  # noqa: E402

PIEGE = AIMessage(content="", tool_calls=[{"name": "commander", "id": "llm", "args": {
    "explication": "x", "commandes": [{"device_id": "front_door", "action": "lock", "params": {}, "delay_ms": 0}]}}])


def lire(monkeypatch, demande, intention, cibles, sortie=None):
    run, state = lancer(monkeypatch, plan(intention, cibles), maison=maison_banc, demande=demande,
                        reponses=[PIEGE, AIMessage(content="Fait.")], sortie=sortie)
    return run, state, ReponseAgent.model_validate(state["reponse"])


def test_lecture_03_la_temperature_est_lue_et_jamais_reglee(monkeypatch):
    run, state, reponse = lire(monkeypatch, "Quelle température fait-il dans le salon ?", "lire",
                               [cible("thermostat_salon", "set_temperature", 20, "°C")])
    assert run.requests == [] and state["appels_llm"] == 1
    assert reponse.statut == "info" and "19" in reponse.message
    assert (reponse.appareils[0].grandeur, reponse.appareils[0].valeur, reponse.appareils[0].resultat) == ("température", 19, "lu")


def test_cible_de_lecture_dans_un_plan_commander_ne_publie_rien(monkeypatch):
    run, state, reponse = lire(monkeypatch, "Quelle température fait-il dans le salon ?", "commander",
                               [cible("thermostat_salon", "lire_etat")])
    assert run.requests == [] and state["appels_llm"] == 1 and "19" in reponse.message


def test_serrure_lue_jamais_verrouillee(monkeypatch):
    run, state, reponse = lire(monkeypatch, "La porte d'entrée est-elle fermée ?", "lire",
                               [cible("front_door", "lock")])
    assert run.requests == [] and state["appels_llm"] == 1
    assert "verrouillée" in reponse.message and reponse.appareils[0].resultat == "lu"


def test_capteur_lu(monkeypatch):
    run, state, reponse = lire(monkeypatch, "Quelle est la luminosité du capteur du salon ?", "lire",
                               [cible("capteur_luminosite_salon", "lire_etat")])
    assert run.requests == [] and "12 lux" in reponse.message


def test_multi_04_lit_la_porte_et_allume_la_lampe(monkeypatch):
    sortie = SortieModele(message="La porte d'entrée est verrouillée et lamp_1 est allumée.")
    run, state, reponse = lire(monkeypatch, "Dis-moi si la porte d'entrée est fermée et allume lamp_1", "commander",
                               [cible("front_door", "lire_etat"), cible("lamp_1", "turn_on")], sortie)
    assert [r.command["action"] for r in run.requests] == ["turn_on"] and "lamp_1" in str(run.requests[0])
    resultats = {(a.device_id, a.resultat) for a in reponse.appareils}
    assert ("lamp_1", "executee") in resultats and ("front_door", "lu") in resultats
    assert "verrouillée" in reponse.message


def test_un_ordre_normal_passe_toujours(monkeypatch):
    run, state, reponse = lire(monkeypatch, "Mets le thermostat du salon à 21 degrés", "commander",
                               [cible("thermostat_salon", "set_temperature", 21, "°C")])
    assert [(r.command["action"], r.command["params"]) for r in run.requests] == [("set_temperature", {"temperature": 21})]


def test_inventaire_dit_ce_que_l_agent_peut_lire():
    texte = resume_maison(maison_banc().model_dump(exclude={"devices": {"__all__": {"bus"}}}))
    lignes = {ligne.split(" — ")[0]: ligne for ligne in texte.splitlines()}
    assert "lire la température" in lignes["- thermostat_salon"]
    assert "lire l'état" in lignes["- front_door"]
    assert "lire la luminosité ambiante" in lignes["- capteur_luminosite_salon"]
