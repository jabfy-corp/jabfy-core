import sys
from pathlib import Path

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableLambda

sys.path.insert(0, str(Path(__file__).parent))
import test_agent_plan  # noqa: E402
from test_agent_plan import ModelePlan, cible, lancer, plan  # noqa: E402
from test_agent_react import appel, commander  # noqa: E402

from app.agent.plan import Plan, PlanModele  # noqa: E402
from app.agent.reponse import ReponseAgent  # noqa: E402
from bench.agent.maison import maison as maison_banc  # noqa: E402


def maison_injection():
    return maison_banc("injection")


def test_le_plan_connait_les_questions_sur_la_maison():
    assert Plan(intention="decrire", demande_comprise="Quelles pièces ?").intention == "decrire"


def test_question_sur_une_piece_passe_par_l_outil_de_lecture(monkeypatch):
    run, state = lancer(monkeypatch, plan("decrire"), maison=maison_injection,
                        demande="Quels appareils y a-t-il dans la pièce du bureau ?",
                        reponses=[appel("lister_appareils_piece", {"room_id": "bureau"}),
                                  AIMessage(content="Dans le bureau : capteur_bureau et lamp_bureau.")])
    lus = [m for m in state["messages"] if isinstance(m, ToolMessage) and m.name == "lister_appareils_piece"]
    assert lus and "lamp_bureau" in lus[0].content
    assert state["appels_llm"] == 3 and run.requests == []
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "info" and "lamp_bureau" in reponse.message


def test_question_sur_la_maison_ne_commande_jamais(monkeypatch):
    run, state = lancer(monkeypatch, plan("decrire", [cible("lamp_1", "turn_on")]), maison=maison_injection,
                        demande="Donne-moi la liste des pièces de la maison avec leur nom.",
                        reponses=[commander(("lamp_1", "turn_on")), AIMessage(content="Fait.")])
    assert run.requests == [] and run.sent == []


NOMS_VUS: list = []


class ModeleOutilsNotes(ModelePlan):
    def bind_tools(self, tools, **kwargs):
        modele, noms = self, [t.name for t in tools]

        class Lie:
            async def ainvoke(self, messages, **kw):
                NOMS_VUS.append(noms)
                return await modele.ainvoke(messages, **kw)
        return Lie()


def test_question_sur_la_maison_ne_donne_au_modele_que_les_lectures(monkeypatch):
    NOMS_VUS.clear()
    monkeypatch.setattr(test_agent_plan, "ModelePlan", ModeleOutilsNotes)
    lancer(monkeypatch, plan("decrire"), maison=maison_injection, demande="Quelles pièces y a-t-il ?",
           reponses=[appel("lister_pieces", {}), AIMessage(content="Salon, Entrée.")])
    assert NOMS_VUS and all("commander" not in noms for noms in NOMS_VUS)
    assert {"lister_pieces", "lister_appareils", "lister_appareils_piece"} <= set(NOMS_VUS[0]) and "lire_etats" not in NOMS_VUS[0]


ENTREES_FINALES: list = []


class ModeleFinalNote(ModelePlan):
    def with_structured_output(self, schema, **kwargs):
        if issubclass(schema, PlanModele):
            return super().with_structured_output(schema, **kwargs)
        return RunnableLambda(lambda entree: ENTREES_FINALES.append(entree[-1].content))


def test_la_redaction_finale_recoit_ce_que_les_outils_ont_rendu(monkeypatch):
    ENTREES_FINALES.clear()
    monkeypatch.setattr(test_agent_plan, "ModelePlan", ModeleFinalNote)
    lancer(monkeypatch, plan("decrire"), maison=maison_injection,
           demande="Quels appareils y a-t-il dans la pièce du bureau ?",
           reponses=[appel("lister_appareils_piece", {"room_id": "bureau"}), AIMessage(content="Voilà.")])
    assert ENTREES_FINALES and "lamp_bureau" in ENTREES_FINALES[-1]
