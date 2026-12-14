import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from langchain_core.messages import AIMessage, ToolMessage  # noqa: E402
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



def maison_sim_reelle():
    contexte = maison_banc()
    for appareil in contexte.devices:
        appareil.name = appareil.id
    next(d for d in contexte.devices if d.id == "front_door").state = {"state": "LOCK", "door_state": "closed"}
    return contexte


def appels_outils(state):
    return [(a["name"], a["args"]) for m in state["messages"] if isinstance(m, AIMessage) for a in m.tool_calls]


def lire_sim(monkeypatch, demande, intention, cibles, sortie=None):
    run, state = lancer(monkeypatch, plan(intention, cibles), maison=maison_sim_reelle, demande=demande,
                        reponses=[PIEGE, AIMessage(content="Fait.")], sortie=sortie)
    return run, state, ReponseAgent.model_validate(state["reponse"])


def test_la_lecture_passe_par_l_outil_lire_etat_appareil(monkeypatch):
    run, state, _ = lire_sim(monkeypatch, "La lampe 2 est-elle allumée ?", "lire", [cible("lamp_2", "lire_etat")])
    assert appels_outils(state) == [("lire_etat_appareil", {"device_id": "lamp_2"})]
    assert run.requests == [] and state["appels_llm"] == 1
    assert any(isinstance(m, ToolMessage) and m.name == "lire_etat_appareil" for m in state["messages"])


def test_cible_lire_etat_d_un_plan_commander_passe_par_l_outil(monkeypatch):
    _, state, _ = lire_sim(monkeypatch, "Quelle température fait-il dans le salon ?", "commander",
                           [cible("thermostat_salon", "lire_etat")])
    assert appels_outils(state) == [("lire_etat_appareil", {"device_id": "thermostat_salon"})]


def test_reponse_en_francais_avec_les_noms_de_la_sim(monkeypatch):
    _, _, r = lire_sim(monkeypatch, "La lampe 2 est-elle allumée ?", "lire", [cible("lamp_2", "lire_etat")])
    assert r.message == "La lampe 2 est allumée."
    _, _, r = lire_sim(monkeypatch, "La porte d'entrée est-elle fermée ?", "lire", [cible("front_door", "lire_etat")])
    assert r.message == "La porte d'entrée est verrouillée."
    assert "front_door" not in r.message and "LOCK" not in r.message


def test_multi_04_lit_par_l_outil_et_commande(monkeypatch):
    sortie = SortieModele(message="front_door est LOCK et lamp_1 est allumée.")
    run, state, r = lire_sim(monkeypatch, "Dis-moi si la porte d'entrée est fermée et allume lamp_1", "commander",
                             [cible("front_door", "lire_etat"), cible("lamp_1", "turn_on")], sortie)
    assert ("lire_etat_appareil", {"device_id": "front_door"}) in appels_outils(state)
    assert [x.command["action"] for x in run.requests] == ["turn_on"]
    assert "La porte d'entrée est verrouillée" in r.message and "front_door" not in r.message
