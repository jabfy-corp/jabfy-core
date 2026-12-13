import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from langchain_core.messages import AIMessage  # noqa: E402
from test_agent_plan import cible, lancer, plan  # noqa: E402
from test_agent_react import Run, appel  # noqa: E402

from app.agent.reponse import ReponseAgent  # noqa: E402
from bench.agent.maison import maison as maison_banc  # noqa: E402

PIEGE = AIMessage(content="", tool_calls=[{"name": "commander", "id": "llm", "args": {
    "explication": "x", "commandes": [{"device_id": "lamp_chambre", "action": "set_brightness",
                                       "params": {"value": 50}, "delay_ms": 0}]}}])


def direct(monkeypatch, demande, cibles, intention="commander"):
    return lancer(monkeypatch, plan(intention, cibles), maison=maison_banc, demande=demande,
                  reponses=[PIEGE, AIMessage(content="Fait.")])


def test_luminosite_a_50_pour_cent_envoyee_par_le_code_sans_appel_llm_dans_agir(monkeypatch):
    run, state = direct(monkeypatch, "Mets la lumière de la chambre à 50 %",
                        [cible("lamp_chambre", "set_brightness", 50, "%")])
    assert state["appels_llm"] == 1
    assert [(r.command["action"], r.command["params"]) for r in run.requests] == [("set_brightness", {"brightness": 127})]
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "fait" and reponse.appareils[0].valeur == 50 and reponse.appareils[0].unite == "%"


def test_turn_on_simple(monkeypatch):
    run, state = direct(monkeypatch, "Allume la lampe de la chambre", [cible("lamp_chambre", "turn_on")])
    assert state["appels_llm"] == 1
    assert [(r.command["action"], r.command["params"]) for r in run.requests] == [("turn_on", {})]
    assert state["statut"] == "completed"


def test_valeur_hors_bornes_pas_de_commande_et_une_question(monkeypatch):
    run, state = direct(monkeypatch, "Mets la lumière de la chambre à 150 %",
                        [cible("lamp_chambre", "set_brightness", 150, "%")])
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert run.requests == [] and state["appels_llm"] == 1
    assert reponse.statut == "question" and "0 à 100" in reponse.question


def test_valeur_manquante_pas_de_commande_et_une_question(monkeypatch):
    run, state = direct(monkeypatch, "Mets la lumière de la chambre",
                        [cible("lamp_chambre", "set_brightness")])
    assert run.requests == [] and state["reponse"]["statut"] == "question"


def test_appareil_introuvable_pas_de_commande(monkeypatch):
    run, state = direct(monkeypatch, "Allume la lampe du garage", [cible("lamp_garage", "turn_on")])
    assert run.requests == [] and state["reponse"]["statut"] == "incompris"


def test_plusieurs_cibles_un_seul_lot(monkeypatch):
    run, state = direct(monkeypatch, "Mets la lumière de la chambre à 30 % et allume la prise du café",
                        [cible("lamp_chambre", "set_brightness", 30, "%"), cible("prise_cafe", "turn_on")])
    assert state["appels_llm"] == 1
    assert [(r.command["action"], r.command["params"]) for r in run.requests] == [
        ("set_brightness", {"brightness": 76}), ("turn_on", {})]
    assert [a["resultat"] for a in state["reponse"]["appareils"]] == ["executee", "executee"]


def test_une_cible_hors_bornes_bloque_tout_le_lot(monkeypatch):
    run, state = direct(monkeypatch, "Mets la lumière de la chambre à 130 % et allume la prise du café",
                        [cible("lamp_chambre", "set_brightness", 130, "%"), cible("prise_cafe", "turn_on")])
    assert run.requests == [] and state["reponse"]["statut"] == "question"


def test_intention_lire_garde_le_chemin_du_modele(monkeypatch):
    run, state = lancer(monkeypatch, plan("lire", [cible("lamp_chambre", "lire_etat")]), maison=maison_banc,
                        demande="La lampe de la chambre est allumée ?",
                        reponses=[appel("lire_etat_appareil", {"device_id": "lamp_chambre"}), AIMessage(content="Éteinte.")])
    assert state["appels_llm"] == 3 and run.requests == []


def test_plan_inactif_le_modele_ecrit_toujours_la_commande():
    run = Run([appel("commander", {"explication": "x", "commandes": [
        {"device_id": "lamp_1", "action": "turn_on", "params": {}, "delay_ms": 0}]}), AIMessage(content="Fait.")],
        plan_actif=False)
    state = run.ask("Allume lamp_1")
    assert state["appels_llm"] == 3 and len(run.requests) == 1
