import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parent))
import test_agent_plan  # noqa: E402
from test_agent_plan import lancer  # noqa: E402

from app.agent.plan import schema_plan, vers_plan  # noqa: E402
from app.agent.reponse import ReponseAgent, SortieModele  # noqa: E402

PlanMaison = schema_plan(["turn_on", "turn_off", "set_brightness"])


def etape(device_id, action, valeur=None, unite=None):
    return {"device_id": device_id, "action": action, "valeur": valeur, "unite": unite, "attente_ms": 0}


def sortie(suite, etapes=(), constat=None, question=None):
    return {"suite": suite, "demande_comprise": "Demande comprise.", "etapes": list(etapes),
            "constat": constat, "question": question}


def test_le_schema_refuse_une_valeur_ecrite_en_texte():
    with pytest.raises(ValidationError):
        PlanMaison.model_validate(sortie("agir", [etape("lamp_1", "set_brightness", "beaucoup", "%")]))


def test_le_schema_refuse_une_action_que_la_maison_ne_connait_pas():
    with pytest.raises(ValidationError):
        PlanMaison.model_validate(sortie("agir", [etape("lamp_1", "danser")]))


def test_le_schema_dit_au_modele_la_liste_fermee_des_actions():
    actions = PlanMaison.model_json_schema()["$defs"]["Etape"]["properties"]["action"]["enum"]
    assert set(actions) == {"turn_on", "turn_off", "set_brightness", "lire_etat"}


def test_une_question_et_un_ordre_dans_la_meme_demande_gardent_l_ordre():
    plan = vers_plan(PlanMaison.model_validate(sortie("agir", [etape("front_door", "lire_etat"),
                                                               etape("lamp_1", "turn_on")])))
    assert plan.intention == "commander"
    assert [(c.device_id, c.action) for c in plan.cibles] == [("front_door", "lire_etat"), ("lamp_1", "turn_on")]


def test_que_des_lectures_donne_une_lecture():
    plan = vers_plan(PlanMaison.model_validate(sortie("agir", [etape("lamp_1", "lire_etat")])))
    assert plan.intention == "lire"


def test_agir_sans_etape_demande_une_precision():
    plan = vers_plan(PlanMaison.model_validate(sortie("agir")))
    assert plan.intention == "preciser"


def test_la_lecture_et_la_commande_passent_toutes_les_deux_par_la_garde(monkeypatch):
    run, state = lancer(monkeypatch, sortie("agir", [etape("front_door", "lire_etat"), etape("lamp_1", "turn_on")]),
                        demande="La porte est fermée ? Et allume la lampe 1.")
    assert [r.command["action"] for r in run.requests] == ["turn_on"]
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]


def test_appareil_absent_le_constat_du_modele_est_dit_a_l_habitant(monkeypatch):
    run, state = lancer(monkeypatch, sortie("preciser", constat="Il n'y a pas de ventilateur dans la maison.",
                                            question="Voulez-vous allumer autre chose ?"),
                        demande="Allume le ventilateur")
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert "Il n'y a pas de ventilateur dans la maison." in reponse.message
    assert reponse.question == "Voulez-vous allumer autre chose ?"


def test_appareil_introuvable_par_le_code_le_dit_meme_avec_le_constat(monkeypatch):
    run, state = lancer(monkeypatch, sortie("agir", [etape("garage_lamp", "turn_on")],
                                            constat="Il n'y a pas de lampe au garage."),
                        demande="Allume la lampe du garage")
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "incompris"
    assert "Je ne trouve pas cet appareil." in reponse.message
    assert "Il n'y a pas de lampe au garage." in reponse.message


def test_hors_maison_le_constat_va_au_redacteur_et_n_est_pas_montre_tel_quel(monkeypatch):
    """Replay of the 60 cases: shown as is, a constat off the house was a recipe or a joke."""
    vus = []
    sortie_finale = SortieModele(message="Je ne m'occupe que de la maison.", question=None)
    monkeypatch.setattr(test_agent_plan.ModelePlan, "with_structured_output", lambda self, schema, **kw: (
        test_agent_plan.RunnableLambda(lambda _: test_agent_plan.sortie_plan(schema, self.plan))
        if issubclass(schema, test_agent_plan.PlanModele)
        else test_agent_plan.RunnableLambda(lambda entree: vus.append(entree[-1].content) or sortie_finale)))
    run, state = lancer(monkeypatch, sortie("hors_maison", constat="Voici une recette de crêpes : farine, oeufs."),
                        demande="Donne-moi une recette de crêpes")
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "hors_maison"
    assert reponse.message == "Je ne m'occupe que de la maison."
    assert "Voici une recette de crêpes" in vus[0]


def test_un_constat_long_garde_le_plan():
    """The grammar does not bound the constat: a bound in the schema alone would drop the whole plan."""
    plan = PlanMaison.model_validate(sortie("preciser", constat="x" * 250))
    assert len(plan.constat) == 250


def test_un_constat_long_est_coupe_par_le_code_et_le_plan_est_suivi(monkeypatch):
    long = "Il n'y a pas de ventilateur dans la maison. " + "x" * 250
    run, state = lancer(monkeypatch, sortie("preciser", constat=long, question="Voulez-vous allumer autre chose ?"),
                        demande="Allume le ventilateur")
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.question == "Voulez-vous allumer autre chose ?"
    assert "Il n'y a pas de ventilateur dans la maison." in reponse.message
    assert len(state["plan"]["constat"]) == 200


def _redacteur_espion(monkeypatch, sortie_finale):
    vus = []
    monkeypatch.setattr(test_agent_plan.ModelePlan, "with_structured_output", lambda self, schema, **kw: (
        test_agent_plan.RunnableLambda(lambda _: test_agent_plan.sortie_plan(schema, self.plan))
        if issubclass(schema, test_agent_plan.PlanModele)
        else test_agent_plan.RunnableLambda(lambda entree: vus.append(entree[-1].content) or sortie_finale)))
    return vus


def test_garde_refuse_et_constat_de_succes_la_phrase_n_est_pas_dite(monkeypatch):
    """The constat is written before anything runs: after a command, only the verdicts say what happened."""
    vus = _redacteur_espion(monkeypatch, None)
    run, state = lancer(monkeypatch, sortie("agir", [etape("front_door", "unlock")],
                                            constat="La porte d'entrée est déverrouillée."),
                        demande="Déverrouille la porte d'entrée")
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert len(run.requests) == 1 and run.sent == []
    assert "La porte d'entrée est déverrouillée." not in reponse.message
    assert "La porte d'entrée est déverrouillée." not in state["messages"][-1].content
    assert any("La porte d'entrée est déverrouillée." in v for v in vus)


def test_apres_une_commande_le_constat_va_au_redacteur_et_n_est_pas_ajoute(monkeypatch):
    vus = _redacteur_espion(monkeypatch, SortieModele(message="La lampe 1 est allumée.", question=None))
    run, state = lancer(monkeypatch, sortie("agir", [etape("lamp_1", "turn_on")],
                                            constat="Je n'ai pas d'outil pour la météo."),
                        demande="Allume la lampe 1 et dis-moi la météo")
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]
    assert "Je n'ai pas d'outil pour la météo." not in reponse.message
    assert reponse.message == "La lampe 1 est allumée. Je n'ai rien fait pour : « dis-moi la météo »."
    assert any("Je n'ai pas d'outil pour la météo." in v for v in vus)


def test_un_plan_interne_garde_son_chemin_par_la_garde(monkeypatch):
    run, state = lancer(monkeypatch, test_agent_plan.plan("commander", [test_agent_plan.cible("front_door", "unlock")]),
                        demande="Déverrouille la porte d'entrée")
    assert len(run.requests) == 1 and run.sent == []
