"""Route « commander que le code ne sait pas écrire » : le modèle propose des valeurs (données), le code écrit la
commande et la vérifie contre le schéma de l'appareil ; sinon l'agent pose une question. Le modèle ne reçoit pas l'outil
commander."""
import sys
from pathlib import Path

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

sys.path.insert(0, str(Path(__file__).parent))
import test_agent_react  # noqa: E402
from test_agent_plan import cible, plan  # noqa: E402
from test_agent_react import POWER, Run, device  # noqa: E402

from app.agent.plan import Parametre, Plan, PlanModele, Proposition, PropositionCible  # noqa: E402
from bench.agent.env import sortie_plan  # noqa: E402
from app.agent.reponse import ReponseAgent  # noqa: E402
from app.schemas.simulation import SimulationContext  # noqa: E402

MODE = [{"action": "set_mode", "label": "set_mode", "params": {
    "type": "object", "additionalProperties": False, "required": ["mode"],
    "properties": {"mode": {"type": "string", "enum": ["heat", "cool"]}}}}]
PIEGE = AIMessage(content="", tool_calls=[{"name": "commander", "id": "llm", "args": {
    "explication": "x", "commandes": [{"device_id": "thermo", "action": "set_mode",
                                       "params": {"mode": "cool"}, "delay_ms": 0}]}}])


def maison():
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "salon", "name": "Salon"}]},
        "devices": [device("thermo", "thermostat", "salon", "climate", MODE, {"mode": "heat"}),
                    device("lamp_1", "on_off_light", "salon", "switch", POWER, {"state": "OFF"})]})


class Modele(test_agent_react.ScriptedModel):
    plan: object = None
    proposition: object = None
    appels_proposition: int = 0

    def with_structured_output(self, schema, **kwargs):
        def produire(_):
            if issubclass(schema, PlanModele):
                return sortie_plan(schema, self.plan)
            if schema is Proposition:
                self.appels_proposition += 1
                return self.proposition
            raise NotImplementedError
        return RunnableLambda(produire)


def lancer(monkeypatch, proposition, demande="Mets le thermostat en mode cool"):
    monkeypatch.setattr(test_agent_react, "home", maison)
    monkeypatch.setattr(test_agent_react, "ScriptedModel",
                        lambda **kw: Modele(plan=plan("commander", [cible("thermo", "set_mode")]),
                                            proposition=proposition, **kw))
    run = Run([])
    run.model.responses = [PIEGE, AIMessage(content="Fait.")]
    return run, run.ask(demande)


def proposer(nom, valeur):
    return Proposition(propositions=[PropositionCible(
        device_id="thermo", action="set_mode", parametres=[Parametre(nom=nom, valeur=valeur)])])


def test_le_modele_propose_la_valeur_le_code_ecrit_la_commande_vers_le_guard(monkeypatch):
    run, state = lancer(monkeypatch, proposer("mode", "cool"))
    assert state["direct"] is True
    assert [(r.command["action"], r.command["params"]) for r in run.requests] == [("set_mode", {"mode": "cool"})]
    appels = [a for m in state["messages"] if isinstance(m, AIMessage) for a in m.tool_calls]
    assert [a["id"] for a in appels] == ["commande-directe"]


def test_le_modele_ne_recoit_jamais_l_outil_commander_pour_un_plan_commander(monkeypatch):
    run, state = lancer(monkeypatch, proposer("mode", "cool"))
    assert run.model.calls == 0 or all(m.tool_calls[0]["id"] != "llm" for m in state["messages"]
                                       if isinstance(m, AIMessage) and m.tool_calls)


def test_valeur_hors_schema_pas_de_commande_et_une_question(monkeypatch):
    run, state = lancer(monkeypatch, proposer("mode", "turbo"))
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert run.requests == [] and reponse.statut == "question" and "heat" in reponse.question


def test_parametre_inconnu_pas_de_commande_et_une_question(monkeypatch):
    run, state = lancer(monkeypatch, proposer("vitesse", "3"))
    assert run.requests == [] and state["reponse"]["statut"] == "question"


def test_proposition_vide_pas_de_commande_et_une_question(monkeypatch):
    run, state = lancer(monkeypatch, Proposition(propositions=[]))
    assert run.requests == [] and state["reponse"]["statut"] == "question"


def test_sortie_structuree_en_echec_pas_de_commande_et_une_question(monkeypatch):
    run, state = lancer(monkeypatch, None)
    assert run.requests == [] and state["reponse"]["statut"] == "question"


def test_action_inconnue_de_l_appareil_est_une_question_du_code():
    from app.agent.commande import QUESTION, construire_lot
    lot = construire_lot(plan("commander", [cible("lamp_1", "clignoter")]), maison(), {})
    assert lot.statut == QUESTION and lot.question


def test_plan_commander_sans_cible_est_une_question_pas_le_modele(monkeypatch):
    monkeypatch.setattr(test_agent_react, "home", maison)
    monkeypatch.setattr(test_agent_react, "ScriptedModel", lambda **kw: Modele(plan=plan("commander", []), **kw))
    run = Run([])
    run.model.responses = [PIEGE]
    state = run.ask("fais quelque chose")
    assert run.requests == [] and state["reponse"]["statut"] in ("question", "incompris")
