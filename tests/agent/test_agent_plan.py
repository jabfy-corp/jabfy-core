import sys
from pathlib import Path

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parent))
import test_agent_react  # noqa: E402
from test_agent_conversion import DIMMER  # noqa: E402
from test_agent_react import Run, SimulationContext, commander, device  # noqa: E402

from app.agent.plan import Cible, Plan, PlanModele, valider_plan  # noqa: E402
from bench.agent.env import sortie_plan  # noqa: E402
from app.agent.reponse import ReponseAgent, SortieModele  # noqa: E402


class ModelePlan(test_agent_react.ScriptedModel):
    plan: object = None
    sortie: object = None

    def with_structured_output(self, schema, **kwargs):
        valeur = self.plan if issubclass(schema, PlanModele) else self.sortie

        def produire(_):
            if isinstance(valeur, Exception):
                raise valeur
            return sortie_plan(schema, valeur) if issubclass(schema, PlanModele) else valeur
        return RunnableLambda(produire)


def maison_dimmer_allume():
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "chambre", "name": "Chambre"}]},
        "devices": [device("lamp_chambre", "dimmable_light", "chambre", "light", DIMMER,
                           {"state": "ON", "brightness": 127})],
    })


def lancer(monkeypatch, plan, reponses=(), sortie=None, maison=None, brouillon_reflexion=False, demande=None):
    if maison:
        monkeypatch.setattr(test_agent_react, "home", maison)
    monkeypatch.setattr(test_agent_react, "ScriptedModel", lambda **kw: ModelePlan(plan=plan, sortie=sortie, **kw))
    run = Run([])
    run.model.responses = ([AIMessage(content="Je réfléchis.")] if brouillon_reflexion else []) + list(reponses)
    if demande is None:
        demande = ", ".join(c.device_id for c in getattr(plan, "cibles", [])) or "go"
    return run, run.ask(demande)


def plan(intention, cibles=(), question=None, comprise="Demande comprise."):
    return Plan(intention=intention, demande_comprise=comprise, cibles=list(cibles), question=question)


def cible(device_id, action, valeur=None, unite=None):
    return Cible(device_id=device_id, action=action, valeur=valeur, unite=unite)


def test_schema_du_plan_refuse_intention_inconnue():
    with pytest.raises(ValidationError):
        Plan(intention="danser", demande_comprise="x", cibles=[], question=None)


def test_preciser_pose_la_question_et_termine_sans_appel_outil(monkeypatch):
    run, state = lancer(monkeypatch, plan("preciser", question="Quelle lampe ?"))
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "question" and reponse.question == "Quelle lampe ?"
    assert run.requests == [] and state["statut"] == "no_action"
    assert "Quelle lampe ?" in state["messages"][-1].content


def test_appareil_inconnu_bascule_en_precision(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("garage_lamp", "turn_on")]))
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "incompris" and run.requests == []
    assert reponse.message == "Je ne trouve pas cet appareil." and "reformul" in reponse.question
    assert reponse.appareils == []


def test_hors_maison_repond_sans_outil(monkeypatch):
    sortie = SortieModele(message="Je ne gère que la maison.", question=None)
    run, state = lancer(monkeypatch, plan("hors_maison"), sortie=sortie)
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "hors_maison" and reponse.message == "Je ne gère que la maison."
    assert run.requests == []


def test_etat_deja_atteint_rien_n_est_envoye(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_1", "turn_off")]))
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "deja_fait" and run.requests == [] and run.sent == []
    assert reponse.appareils[0].resultat == "lu" and reponse.appareils[0].valeur == "éteinte"


def maison_lampe_salon():
    lampe = device("lamp_1", "on_off_light", "salon", "switch", test_agent_react.POWER, {"state": "OFF"})
    lampe["name"] = "la lampe du salon"
    verrou = device("front_door", "door_lock", "entree", "lock", [], {"state": "LOCKED"})
    verrou["name"] = "la porte d'entrée"
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "salon", "name": "Salon"},
                                                             {"id": "entree", "name": "Entrée"}]},
        "devices": [lampe, verrou]})


def test_deja_fait_ecrit_par_le_code_avec_le_nom_de_l_inventaire_et_l_etat_en_francais(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_1", "turn_off")]), maison=maison_lampe_salon)
    assert state["reponse"]["message"] == "C'est déjà le cas : la lampe du salon est éteinte."
    assert "lamp_1" not in state["reponse"]["message"]


@pytest.mark.parametrize("etat,mot", [("ON", "allumée"), ("OFF", "éteinte"), ("LOCKED", "verrouillée"),
                                      ("UNLOCKED", "déverrouillée")])
def test_etats_ecrits_au_feminin_en_francais(etat, mot):
    from app.agent.reponse import ETATS
    assert ETATS[etat] == mot


def test_luminosite_deja_atteinte_donnee_en_pourcentage(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_chambre", "set_brightness", 50, "%")]),
                        maison=maison_dimmer_allume)
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "deja_fait" and run.requests == []
    assert (reponse.appareils[0].valeur, reponse.appareils[0].unite) == (50, "%")
    assert "50 %" in reponse.message


def test_etat_different_la_commande_part(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_1", "turn_on")]),
                        reponses=[commander(("lamp_1", "turn_on")), AIMessage(content="Allumée.")])
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]
    assert ReponseAgent.model_validate(state["reponse"]).statut == "fait"


def commande_du_modele(device_id, action, *autres):
    """The plan as the model writes it in the house schema: the fake model does not turn it into a reading."""
    return {"suite": "agir", "demande_comprise": "Demande comprise.", "constat": None, "question": None,
            "etapes": [{"device_id": d, "action": a, "valeur": None, "unite": None, "attente_ms": 0}
                       for d, a in [(device_id, action), *autres]]}


def tour_suivant(run, texte):
    import asyncio
    from langchain_core.messages import HumanMessage
    from app.agent.graphe import config_run
    return asyncio.run(run.graph.ainvoke({"messages": [HumanMessage(texte)]}, config_run("tour-2", "run")))


def test_une_question_ne_devient_pas_une_commande_sans_l_accord_de_l_habitant(monkeypatch):
    run, state = lancer(monkeypatch, commande_du_modele("lamp_1", "turn_on"), demande="La lampe 1 est allumée ?")
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert run.requests == [] and run.sent == []
    assert reponse.statut == "question" and "oui ou non" in reponse.question
    tour_suivant(run, "oui")
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]


def test_une_question_puis_non_rien_n_est_envoye(monkeypatch):
    run, state = lancer(monkeypatch, commande_du_modele("lamp_1", "turn_on"), demande="Est-ce que la lampe 1 est allumée")
    assert run.requests == []
    state = tour_suivant(run, "non")
    assert run.requests == [] and run.sent == []


def test_l_accord_donne_a_l_agent_ne_passe_pas_la_garde(monkeypatch):
    run, state = lancer(monkeypatch, commande_du_modele("front_door", "unlock"),
                        demande="La porte d'entrée est-elle verrouillée ?")
    assert run.requests == []
    tour_suivant(run, "oui")
    assert len(run.requests) == 1 and run.sent == []


def test_une_demande_polie_avec_un_point_d_interrogation_agit(monkeypatch):
    run, state = lancer(monkeypatch, commande_du_modele("lamp_1", "turn_on"), demande="Tu peux allumer la lampe 1 ?")
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]


def test_un_ordre_a_cote_d_une_question_sur_un_autre_appareil_agit(monkeypatch):
    run, state = lancer(monkeypatch, commande_du_modele("lamp_1", "turn_on", ("front_door", "lire_etat")),
                        demande="Allume la lampe 1 et la porte est fermée ?")
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]


def test_sans_plan_la_commande_du_modele_sur_une_question_attend_aussi_l_accord():
    run = Run([commander(("lamp_1", "turn_on")), AIMessage(content="Allumée.")], plan_actif=False)
    state = run.ask("La lampe 1 est allumée ?")
    assert run.requests == [] and run.sent == []
    assert ReponseAgent.model_validate(state["reponse"]).statut == "question"


def test_plan_non_conforme_retombe_sur_la_reflexion_libre(monkeypatch):
    run, state = lancer(monkeypatch, ValueError("json invalide"),
                        reponses=[commander(("lamp_1", "turn_on")), AIMessage(content="Fait.")],
                        brouillon_reflexion=True)
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]
    assert ReponseAgent.model_validate(state["reponse"]).statut == "fait"


def test_unite_du_plan_corrigee_par_le_code():
    contexte = test_agent_react.home()
    corrige = valider_plan(plan("commander", [cible("lamp_1", "turn_on")]), contexte)
    assert corrige.intention == "commander"
    sale = Plan(intention="commander", demande_comprise="x", question=None,
                cibles=[cible("lamp_1", "set_brightness", 50, "°C")])
    assert valider_plan(sale, contexte).cibles[0].unite == "%"


def test_preciser_sans_question_recoit_une_question_par_defaut():
    assert valider_plan(plan("preciser"), test_agent_react.home()).question


def test_hors_maison_efface_les_cibles_et_la_question_inventees():
    brut = plan("hors_maison", [cible("lamp_1", "turn_on", "on_off_light", "Salon")], question="Capitale ?")
    corrige = valider_plan(brut, test_agent_react.home())
    assert corrige.cibles == [] and corrige.question is None


def test_appareil_inconnu_dit_qu_il_est_introuvable_et_demande_de_reformuler(monkeypatch):
    run, state = lancer(monkeypatch, plan("lire", [cible("garage_lamp", "lire_etat")]))
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.message == "Je ne trouve pas cet appareil."
    assert reponse.question == "Pouvez-vous reformuler ?" and run.requests == []
    assert state["messages"][-1].content == f"{reponse.message} {reponse.question}"


ENTREES: list = []


class ModeleEspion(test_agent_react.ScriptedModel):
    plan: object = None
    sortie: object = None

    def _generate(self, messages, *args, **kwargs):
        ENTREES.append(messages)
        return super()._generate(messages, *args, **kwargs)

    def with_structured_output(self, schema, **kwargs):
        valeur = sortie_plan(schema, self.plan) if issubclass(schema, PlanModele) else self.sortie
        return RunnableLambda(lambda _: valeur)


def test_les_cibles_du_plan_sont_dans_la_note_de_agir():
    from app.agent.noeuds import _note_plan
    note = _note_plan(plan("commander", [cible("lamp_1", "turn_on")]).model_dump())
    assert "lamp_1 turn_on" in note and "Plan validé" in note


def test_plan_vise_lamp_1_mais_agir_tente_lamp_2_rien_n_est_envoye_et_une_question_est_posee(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_1", "turn_on"), cible("lamp_1", "unlock")]),
                        reponses=[commander(("lamp_2", "turn_on")), AIMessage(content="lamp_2 allumée.")],
                        sortie=SortieModele(message="lamp_2 allumée.", question=None))
    assert run.sent == [] and run.requests == []
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "question" and reponse.question and reponse.appareils == []
    assert state["messages"][-1].content == f"{reponse.message} {reponse.question}"


def test_action_hors_plan_sur_le_bon_appareil_n_est_pas_envoyee(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_1", "turn_on"), cible("lamp_1", "unlock")]),
                        reponses=[commander(("lamp_1", "turn_off"))])
    assert run.sent == [] and ReponseAgent.model_validate(state["reponse"]).statut == "question"


def test_commande_conforme_au_plan_part_toujours_au_guard(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_1", "turn_on"), cible("lamp_2", "turn_on")]),
                        reponses=[commander(("lamp_1", "turn_on"), ("lamp_2", "turn_on")), AIMessage(content="Fait.")])
    assert len(run.sent) == 2


def test_plan_desactive_la_reflexion_libre_remplace_le_plan(monkeypatch):
    monkeypatch.setattr(test_agent_react, "ScriptedModel",
                        lambda **kw: ModelePlan(plan=plan("commander", [cible("lamp_1", "turn_off")]), **kw))
    run = Run([commander(("lamp_2", "turn_on")), AIMessage(content="Fait.")], plan_actif=False)
    state = run.ask()
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_2/set"] and state["plan"] is None
    assert ReponseAgent.model_validate(state["reponse"]).statut == "fait"


def test_plan_actif_par_defaut(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_1", "turn_off")]))
    assert state["plan"] is not None and run.requests == []


def test_erreur_400_du_serveur_sur_le_plan_retombe_sur_la_reflexion_libre(monkeypatch):
    run, state = lancer(monkeypatch, mauvaise_requete(),
                        reponses=[commander(("lamp_1", "turn_on")), AIMessage(content="Fait.")],
                        brouillon_reflexion=True)
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]
    assert ReponseAgent.model_validate(state["reponse"]).statut == "fait"


def test_erreur_400_du_serveur_sur_la_reponse_retombe_sur_le_brouillon(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_1", "turn_on")]),
                        reponses=[], sortie=mauvaise_requete())
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "fait" and reponse.message == "C'est fait."


def mauvaise_requete():
    requete = httpx.Request("POST", "http://passerelle/v1/chat/completions")
    return openai.BadRequestError("schema refuse", response=httpx.Response(400, request=requete), body=None)
