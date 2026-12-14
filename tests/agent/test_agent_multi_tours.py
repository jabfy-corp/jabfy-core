"""Conversation sur plusieurs tours : un même fil (thread_id) garde l'échange, chaque tour repart d'un état propre."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import test_agent_react
from jabfy_bus.config import load_config
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableLambda
from pydantic import Field
from test_agent_lecture_plusieurs import maison_salon
from test_agent_plan import cible, plan

from app.agent.graphe import config_run
from app.agent.plan import Plan, PlanModele
from bench.agent.env import sortie_plan
from app.agent.reponse import ReponseAgent, SortieModele
from app.core.action_orchestrator import ActionOrchestrator, Job
from app.core.bus_runtime import BusRuntime
from app.core.config import DEFAULT_BUS_CONFIG
from app.core.run_journal import RunJournal
from app.schemas.simulation import ProposalRequest, SimulationContext
from bench.agent.maison import POWER, device

QUESTION = "Voulez-vous connaître la température du salon ?"


class ModeleTours(test_agent_react.ScriptedModel):
    """One plan per turn; records what the plan and the final-answer calls receive."""
    plans: list = Field(default_factory=list)
    sortie: object = None
    vus_plan: list = Field(default_factory=list)
    vus_sortie: list = Field(default_factory=list)

    def with_structured_output(self, schema, **kwargs):
        def produire(entree):
            if issubclass(schema, PlanModele):
                self.vus_plan.append(entree)
                return sortie_plan(schema, self.plans.pop(0))
            self.vus_sortie.append(entree)
            return self.sortie
        return RunnableLambda(produire)


def run_tours(monkeypatch, plans, maison=None, reponses=(), sortie=None):
    if maison:
        monkeypatch.setattr(test_agent_react, "home", maison)
    modele = {}

    def fabrique(**kw):
        modele["m"] = ModeleTours(plans=list(plans), sortie=sortie, vus_plan=[], vus_sortie=[], **kw)
        return modele["m"]
    monkeypatch.setattr(test_agent_react, "ScriptedModel", fabrique)
    run = test_agent_react.Run([])
    run.model.responses = list(reponses)
    return run, modele["m"]


def tour(run, texte, run_id, conversation="conv-1"):
    return asyncio.run(run.graph.ainvoke({"messages": [HumanMessage(texte)]}, config_run(run_id, conversation)))


def test_oui_apres_une_question_lit_ce_que_la_question_proposait(monkeypatch):
    run, modele = run_tours(monkeypatch, [plan("preciser", question=QUESTION),
                                          plan("lire", [cible("salon_thermostat", "lire_etat")])],
                            maison=maison_salon())
    premier = ReponseAgent.model_validate(tour(run, "regarde la temp de la cuisine", "r1")["reponse"])
    assert premier.question == QUESTION
    etat = tour(run, "oui", "r2")
    reponse = ReponseAgent.model_validate(etat["reponse"])
    assert reponse.statut == "info" and [a.device_id for a in reponse.appareils] == ["salon_temp"]
    assert "21,6" in reponse.message
    vus = [m.content for m in modele.vus_plan[1] if isinstance(m, (HumanMessage, AIMessage))]
    assert "regarde la temp de la cuisine" in vus and any(QUESTION in str(c) for c in vus) and vus[-1] == "oui"


def test_oui_a_une_question_que_le_code_ne_sait_pas_lire_garde_le_plan_du_modele(monkeypatch):
    question = "La cuisine n'a pas de capteur. Voulez-vous connaître la température du salon à la place ?"
    run, _ = run_tours(monkeypatch, [plan("preciser", question=question),
                                     plan("lire", [cible("salon_temp", "lire_etat")])], maison=maison_salon())
    tour(run, "regarde la temp de la cuisine", "r1")
    reponse = ReponseAgent.model_validate(tour(run, "oui", "r2")["reponse"])
    assert reponse.statut == "info" and [a.device_id for a in reponse.appareils] == ["salon_temp"]


def test_scenario_de_joan_demande_double_puis_oui(monkeypatch):
    """Live run 055e71eb: the model planned the lamp and the salon sensor and asked about the kitchen; the code
    replaced its question by « Pouvez-vous reformuler ? » because « la cuisine » holds no temperature sensor."""
    question = ("Il n'y a pas de capteur de température en cuisine : seul salon_temp (Salon) mesure la température. "
                "Veux-tu que je lise celui du salon ?")
    premier_plan = plan("commander", [cible("lamp_1", "turn_on"), cible("salon_temp", "lire_etat")], question=question)
    run, _ = run_tours(monkeypatch, [premier_plan, plan("lire", [cible("salon_temp", "lire_etat")])],
                       maison=maison_salon())
    premier = ReponseAgent.model_validate(
        tour(run, "allume la lampe 1 du salon et regarde la temp de la cuisine", "r1")["reponse"])
    assert premier.statut == "question" and premier.question == question and run.requests == []
    reponse = ReponseAgent.model_validate(tour(run, "oui", "r2")["reponse"])
    assert reponse.statut == "info" and [a.device_id for a in reponse.appareils] == ["salon_temp"]
    assert "21,6" in reponse.message


def maison_salon_cuisine():
    """Like the demo house: two sensors in the salon, a smoke detector but no temperature sensor in the kitchen."""
    appareils = [
        device("lamp_1", "on_off_light", "salon", "Salon", "switch", POWER, {"state": "OFF"}),
        device("salon_motion", "motion_sensor", "salon", "Salon", "binary_sensor", [], {"occupancy": False}),
        device("salon_temp", "temperature_sensor", "salon", "Salon", "sensor", [], {"temperature": 21.6}),
        device("kitchen_light", "on_off_light", "cuisine", "Cuisine", "switch", POWER, {"state": "OFF"}),
        device("smoke_detector", "smoke_sensor", "cuisine", "Cuisine", "binary_sensor", [], {"smoke": False}),
    ]
    for appareil, nom in zip(appareils, ("Lampe du salon", "Mouvement salon", "Température salon",
                                         "Éclairage cuisine", "Détecteur de fumée")):
        appareil["name"] = nom
    return lambda: SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "salon", "name": "Salon"},
                                                              {"id": "cuisine", "name": "Cuisine"}]},
        "devices": appareils})


def test_oui_a_une_question_qui_nomme_plusieurs_appareils_ne_redemande_pas_lequel(monkeypatch):
    """Live pile agent-p: the code read the agent's own question as a request and found several devices in it
    (« Détecteur de fumée ou Température salon ? »), so « oui » got a new question instead of the reading."""
    question = ("Je ne trouve pas de capteur de température dans la cuisine. "
                "Veux-tu que je lise le capteur du salon ?")
    premier_plan = plan("preciser", question=question)
    second_plan = plan("commander", [cible("lamp_1", "turn_on"), cible("salon_temp", "lire_etat")])
    run, _ = run_tours(monkeypatch, [premier_plan, second_plan], maison=maison_salon_cuisine(),
                       reponses=[AIMessage(content="Fait.")])
    assert ReponseAgent.model_validate(
        tour(run, "allume la lampe 1 du salon et regarde la temp de la cuisine", "r1")["reponse"]).question == question
    reponse = ReponseAgent.model_validate(tour(run, "oui", "r2")["reponse"])
    assert reponse.statut != "question", reponse.question
    assert "salon_temp" in [a.device_id for a in reponse.appareils], reponse


def test_oui_sans_question_precedente_reste_incompris(monkeypatch):
    run, _ = run_tours(monkeypatch, [plan("lire", [cible("salon_temp", "lire_etat")])], maison=maison_salon())
    reponse = ReponseAgent.model_validate(tour(run, "oui", "r1")["reponse"])
    assert reponse.statut == "incompris"


def test_deux_fils_differents_ne_se_voient_pas(monkeypatch):
    run, _ = run_tours(monkeypatch, [plan("preciser", question=QUESTION),
                                     plan("lire", [cible("salon_thermostat", "lire_etat")])],
                       maison=maison_salon())
    tour(run, "regarde la temp de la cuisine", "r1", "conv-1")
    etat = tour(run, "oui", "r2", "conv-2")
    assert [m.content for m in etat["messages"] if isinstance(m, HumanMessage)] == ["oui"]
    assert ReponseAgent.model_validate(etat["reponse"]).statut == "incompris"


def test_les_etapes_repartent_de_zero_a_chaque_tour(monkeypatch):
    run, _ = run_tours(monkeypatch, [plan("preciser", question=QUESTION), plan("preciser", question="Laquelle ?")],
                       maison=maison_salon())
    tour(run, "regarde la temp de la cuisine", "r1")
    etat = tour(run, "oui", "r2")
    assert [e["type"] for e in etat["etapes"]].count("debut") == 1


def test_une_commande_directe_du_tour_precedent_n_est_pas_dite_non_tentee(monkeypatch):
    run, _ = run_tours(monkeypatch, [plan("commander", [cible("lamp_1", "turn_on")]),
                                     plan("commander", [cible("lamp_2", "turn_off")])],
                       maison=maison_salon(), reponses=[AIMessage(content="Fait."), AIMessage(content="Fait.")])
    tour(run, "allume lamp_1", "r1")
    etat = tour(run, "eteins lamp_2", "r2")
    reponse = ReponseAgent.model_validate(etat["reponse"])
    assert [a.device_id for a in reponse.appareils] == ["lamp_2"]
    assert all(a.resultat != "non_tentee" for a in reponse.appareils)


def test_le_brouillon_ne_reprend_pas_la_reponse_du_tour_precedent(monkeypatch):
    run, modele = run_tours(monkeypatch, [plan("commander", [cible("lamp_1", "turn_on")]),
                                          plan("commander", [cible("lamp_2", "turn_off")])],
                            maison=maison_salon(), reponses=[AIMessage(content="Fait.")] * 2)
    tour(run, "allume lamp_1", "r1")
    tour(run, "eteins lamp_2", "r2")
    assert len(modele.vus_sortie) == 2
    assert str(modele.vus_sortie[1][-1].content).split("Ton brouillon :")[-1].strip() == ""


def test_la_reponse_finale_voit_la_question_a_laquelle_oui_repond(monkeypatch):
    sortie = SortieModele(message="C'est allumé.", question=None)
    run, modele = run_tours(monkeypatch, [plan("preciser", question="Voulez-vous allumer la lampe lamp_1 ?"),
                                          plan("commander", [cible("lamp_1", "turn_on")])],
                            maison=maison_salon(), sortie=sortie)
    tour(run, "il fait sombre", "r1")
    etat = tour(run, "oui", "r2")
    assert run.requests and ReponseAgent.model_validate(etat["reponse"]).statut == "fait"
    demande = str(modele.vus_sortie[-1][-1].content).split("\n")[0]
    assert "Voulez-vous allumer la lampe lamp_1 ?" in demande and demande.endswith("oui")


def test_la_requete_accepte_un_identifiant_de_conversation():
    requete = ProposalRequest.model_validate({"model": "m", "prompt": "oui", "conversation_id": "conv-1"})
    assert requete.conversation_id == "conv-1"
    assert ProposalRequest.model_validate({"model": "m", "prompt": "oui"}).conversation_id is None


def test_l_orchestrateur_garde_le_fil_d_une_conversation(monkeypatch):
    _, modele = run_tours(monkeypatch, [plan("preciser", question=QUESTION),
                                          plan("lire", [cible("salon_thermostat", "lire_etat")])],
                            maison=maison_salon())
    runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies)
    journal = RunJournal()
    journal.attach(runtime.bus)
    orchestrator = ActionOrchestrator(runtime, journal, fetch_context=maison_salon(),
                                      agent_model=lambda name: modele)
    for run_id, texte in (("r1", "regarde la temp de la cuisine"), ("r2", "oui")):
        journal.create(run_id, source="prompt", model="m", request=texte)
        asyncio.run(orchestrator._run(Job(run_id, "m", texte, conversation_id="conv-1")))
    reponse = journal.get("r2")["reponse"]
    assert reponse["statut"] == "info" and [a["device_id"] for a in reponse["appareils"]] == ["salon_temp"]


def test_l_appareil_choisi_au_tour_precedent_leve_l_ambiguite_du_tour_suivant(monkeypatch):
    """Voice page 14/12: « la lampe » named both lamps of the house, so the code asked which one again although
    the previous turn of the same conversation had just settled the salon lamp."""
    question = "Vouliez-vous parler de la lampe du salon ou de l'éclairage de la cuisine ?"
    plans = [plan("preciser", question=question), plan("commander", [cible("lamp_1", "turn_on")]),
             plan("commander", [cible("lamp_1", "turn_on")])]
    run, _ = run_tours(monkeypatch, plans, maison=maison_salon_cuisine(),
                       reponses=[AIMessage(content="Fait."), AIMessage(content="Fait.")])
    tour(run, "Allume la lampe du bureau.", "r1")
    tour(run, "Oui, je parlais de la lampe du salon.", "r2")
    etat = tour(run, "Je veux allumer la lampe à 50%.", "r3")
    reponse = ReponseAgent.model_validate(etat["reponse"])
    assert reponse.statut != "question", reponse.question
    assert [e["appareils"] for e in etat["etapes"] if e["type"] == "trouver"] == [["lamp_1"]]


def test_sans_tour_precedent_la_lampe_reste_ambigue(monkeypatch):
    run, _ = run_tours(monkeypatch, [plan("commander", [cible("lamp_1", "turn_on")])], maison=maison_salon_cuisine())
    reponse = ReponseAgent.model_validate(tour(run, "Je veux allumer la lampe à 50%.", "r1")["reponse"])
    assert reponse.statut == "question"
    assert "Éclairage cuisine" in reponse.question
