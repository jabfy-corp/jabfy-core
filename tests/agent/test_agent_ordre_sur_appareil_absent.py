"""Un ordre sur un appareil qui n'existe pas, à côté d'un ordre sur un appareil trouvé, ne bloque pas le second :
la commande passe par la garde et la réponse dit ce qui n'a pas été fait. Si rien n'est trouvé, on redemande."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_agent_plan import cible, lancer, plan  # noqa: E402
from test_agent_trouver_rejeu import contexte_reel  # noqa: E402

from app.agent.reponse import ReponseAgent  # noqa: E402
from app.agent.trouver import trouver_appareil  # noqa: E402
from bench.agent.maison import maison as maison_banc  # noqa: E402

DEMANDE = "Allume la lampe 1 du salon et ouvre la fenêtre de la cuisine"
CONSTAT = "Aucune fenêtre dans la cuisine."


def plan_du_modele():
    return plan("commander", [cible("lamp_1", "turn_on")]).model_copy(update={"constat": CONSTAT})


def test_l_ordre_sur_l_appareil_trouve_est_garde_et_l_autre_est_cite():
    trouve = trouver_appareil(plan_du_modele(), DEMANDE, contexte_reel())
    assert trouve.intention == "commander" and [c.device_id for c in trouve.cibles] == ["lamp_1"]
    assert trouve.ignores == ["ouvre la fenêtre de la cuisine"]


def test_la_lampe_s_allume_et_la_reponse_dit_rien_pour_la_fenetre(monkeypatch):
    run, state = lancer(monkeypatch, plan_du_modele(), maison=lambda: maison_banc("base"), demande=DEMANDE)
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert [r.command["action"] for r in run.requests] == ["turn_on"]
    assert "Je n'ai rien fait pour : « ouvre la fenêtre de la cuisine »." in reponse.message


@pytest.mark.parametrize("demande", ["Ouvre la fenêtre de la cuisine", "Allume la lampe du garage et ouvre la fenêtre"])
def test_aucun_appareil_trouve_garde_la_demande_de_reformuler(demande):
    trouve = trouver_appareil(plan("commander", []), demande, contexte_reel())
    assert trouve.intention == "preciser" and trouve.question == "Pouvez-vous reformuler ?"


def test_un_appareil_du_plan_que_le_code_ne_trouve_pas_fait_toujours_poser_la_question():
    propose = plan("commander", [cible("lamp_2", "turn_off"), cible("ventilateur", "turn_off")])
    assert trouver_appareil(propose, "Éteins la lampe 2, et le ventilateur", contexte_reel()).intention == "preciser"
