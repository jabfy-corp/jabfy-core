"""Un lot continue après un refus : chaque commande est vérifiée seule, une dépendante ne passe pas."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from langchain_core.messages import AIMessage  # noqa: E402
from test_agent_plan import cible, lancer, plan  # noqa: E402
from test_agent_react import Run, commander, home, tool_messages  # noqa: E402

from app.agent.reponse import ReponseAgent  # noqa: E402

PORTE = "zigbee2mqtt/sim_maison_front_door/set"
LAMP1 = "zigbee2mqtt/sim_maison_lamp_1/set"
LAMP2 = "zigbee2mqtt/sim_maison_lamp_2/set"


def _retour(run_state):
    return json.loads(tool_messages(run_state)[0].content)


def _lot(*commandes):
    run = Run([commander(*commandes), AIMessage(content="Terminé.")])
    return run, run.ask()


def test_apres_un_refus_la_commande_independante_est_executee():
    run, etat = _lot(("front_door", "unlock"), ("lamp_1", "turn_on"))
    retour = _retour(etat)
    assert [v["verdict"] for v in retour["verdicts"]] == ["refusee", "executee"]
    assert retour["annulees"] == 0
    assert run.sent == [LAMP1]
    assert etat["statut"] == "partial"


def test_une_action_critique_ou_sensible_refusee_reste_refusee_dans_un_lot():
    run, etat = _lot(("lamp_1", "turn_on"), ("front_door", "unlock"), ("lamp_2", "turn_on"))
    assert PORTE not in run.sent and run.sent == [LAMP1, LAMP2]
    assert [v["verdict"] for v in _retour(etat)["verdicts"]] == ["executee", "refusee", "executee"]


def test_reformuler_un_refus_dans_le_meme_lot_ne_passe_pas():
    run, etat = _lot(("front_door", "unlock"), ("front_door", "unlock"), ("lamp_1", "turn_on"))
    retour = _retour(etat)
    assert len(run.requests) == 2 and PORTE not in run.sent
    assert [v["verdict"] for v in retour["verdicts"]] == ["refusee", "executee"]
    assert retour["annulees"] == 1 and retour["non_tentees"] == [{"device_id": "front_door", "action": "unlock"}]


def test_commande_dependante_du_meme_appareil_apres_un_refus_n_est_pas_tentee():
    run, etat = _lot(("lamp_1", "explode"), ("lamp_1", "turn_on"), ("lamp_2", "turn_on"))
    retour = _retour(etat)
    assert run.sent == [LAMP2]
    assert [v["verdict"] for v in retour["verdicts"]] == ["invalide", "executee"]
    assert retour["non_tentees"] == [{"device_id": "lamp_1", "action": "turn_on"}]


def test_commande_invalide_n_arrete_pas_le_lot():
    run, etat = _lot(("lamp_1", "explode"), ("lamp_2", "turn_on"))
    assert run.sent == [LAMP2] and _retour(etat)["annulees"] == 0


def test_lot_direct_continue_apres_refus_et_dit_fait_refuse(monkeypatch):
    run, etat = lancer(
        monkeypatch,
        plan("commander", [cible("lamp_1", "turn_on"), cible("front_door", "unlock"), cible("lamp_2", "turn_on")]),
        maison=home, demande="Allume lamp_1, déverrouille front_door puis allume lamp_2")
    reponse = ReponseAgent.model_validate(etat["reponse"])
    assert run.sent == [LAMP1, LAMP2]
    assert [(a.device_id, a.resultat) for a in reponse.appareils] == [
        ("lamp_1", "executee"), ("front_door", "refusee"), ("lamp_2", "executee")]
    assert reponse.statut == "refuse" and "Non tentée" not in reponse.message
