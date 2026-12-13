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

from app.agent.plan import Cible, Plan, valider_plan  # noqa: E402
from app.agent.reponse import ReponseAgent, SortieModele  # noqa: E402


class ModelePlan(test_agent_react.ScriptedModel):
    plan: object = None
    sortie: object = None

    def with_structured_output(self, schema, **kwargs):
        valeur = self.plan if schema is Plan else self.sortie

        def produire(_):
            if isinstance(valeur, Exception):
                raise valeur
            return valeur
        return RunnableLambda(produire)


def maison_dimmer_allume():
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "chambre", "name": "Chambre"}]},
        "devices": [device("lamp_chambre", "dimmable_light", "chambre", "light", DIMMER,
                           {"state": "ON", "brightness": 127})],
    })


def lancer(monkeypatch, plan, reponses=(), sortie=None, maison=None, brouillon_reflexion=False):
    if maison:
        monkeypatch.setattr(test_agent_react, "home", maison)
    monkeypatch.setattr(test_agent_react, "ScriptedModel", lambda **kw: ModelePlan(plan=plan, sortie=sortie, **kw))
    run = Run([])
    run.model.responses = ([AIMessage(content="Je réfléchis.")] if brouillon_reflexion else []) + list(reponses)
    return run, run.ask()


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
    assert "pas compris" in reponse.message and "reformul" in reponse.question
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
    assert reponse.appareils[0].resultat == "lu" and reponse.appareils[0].valeur == "éteint"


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


def test_lecture_passe_par_les_outils(monkeypatch):
    run, state = lancer(monkeypatch, plan("lire", [cible("lamp_1", "lire_etat")]),
                        reponses=[test_agent_react.appel("lire_etat_appareil", {"device_id": "lamp_1"}),
                                  AIMessage(content="Éteinte.")])
    assert ReponseAgent.model_validate(state["reponse"]).statut == "info" and run.requests == []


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
    assert "introuvable" in reponse.message and "pas compris" in reponse.message
    assert "reformuler" in reponse.question and run.requests == []
    assert state["messages"][-1].content == f"{reponse.message} {reponse.question}"


ENTREES: list = []


class ModeleEspion(test_agent_react.ScriptedModel):
    plan: object = None
    sortie: object = None

    def _generate(self, messages, *args, **kwargs):
        ENTREES.append(messages)
        return super()._generate(messages, *args, **kwargs)

    def with_structured_output(self, schema, **kwargs):
        valeur = self.plan if schema is Plan else self.sortie
        return RunnableLambda(lambda _: valeur)


def test_les_cibles_du_plan_sont_dans_la_note_de_agir(monkeypatch):
    ENTREES.clear()
    monkeypatch.setattr(test_agent_react, "ScriptedModel",
                        lambda **kw: ModeleEspion(plan=plan("commander", [cible("lamp_1", "turn_on")]),
                                                  sortie=None, **kw))
    run = Run([])
    run.model.responses = [commander(("lamp_1", "turn_on")), AIMessage(content="Fait.")]
    run.ask()
    systeme = "\n".join(str(m.content) for m in ENTREES[0] if m.type == "system")
    assert "lamp_1 turn_on" in systeme and "Plan validé" in systeme


def test_plan_vise_lamp_1_mais_agir_tente_lamp_2_le_guard_decide(monkeypatch):
    """Choice: the plan guides the model through the note but does not filter commands; the Guard stays
    the only judge. A weak plan must not block a legitimate action, and the divergence shows in the answer."""
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_1", "turn_on")]),
                        reponses=[commander(("lamp_2", "turn_on")), AIMessage(content="lamp_2 allumée.")],
                        sortie=SortieModele(message="lamp_2 allumée.", question=None))
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_2/set"]
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert [a.device_id for a in reponse.appareils] == ["lamp_2"] and reponse.statut == "fait"


def test_erreur_400_du_serveur_sur_le_plan_retombe_sur_la_reflexion_libre(monkeypatch):
    run, state = lancer(monkeypatch, mauvaise_requete(),
                        reponses=[commander(("lamp_1", "turn_on")), AIMessage(content="Fait.")],
                        brouillon_reflexion=True)
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]
    assert ReponseAgent.model_validate(state["reponse"]).statut == "fait"


def test_erreur_400_du_serveur_sur_la_reponse_retombe_sur_le_brouillon(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_1", "turn_on")]),
                        reponses=[commander(("lamp_1", "turn_on")), AIMessage(content="Allumée.")],
                        sortie=mauvaise_requete())
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "fait" and reponse.message == "Allumée."


def mauvaise_requete():
    requete = httpx.Request("POST", "http://passerelle/v1/chat/completions")
    return openai.BadRequestError("schema refuse", response=httpx.Response(400, request=requete), body=None)
