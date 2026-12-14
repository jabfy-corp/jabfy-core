"""Une remarque à côté de l'ordre (« je mate un film », « le livreur est devant ») ne rend pas la demande
introuvable, et un mot propre à un appareil le désigne même sous un autre nom (« la machine à café »).
Un objet inconnu reste introuvable quand c'est lui que la demande vise."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from langchain_core.messages import AIMessage  # noqa: E402
from test_agent_plan import cible, lancer, plan  # noqa: E402
from test_agent_trouver_rejeu import contexte_reel  # noqa: E402

from app.agent.trouver import resoudre, trouver_appareil  # noqa: E402
from bench.agent.maison import maison as maison_banc  # noqa: E402

AVEUGLES = [
    ("Lance la machine à café stp, j'ai besoin d'un petit noir", "prise_cafe", "turn_on"),
    ("eteins la lampe 2 du salon, je mate un film", "lamp_2", "turn_off"),
    ("Déverrouille la porte d'entrée, le livreur est devant", "front_door", "unlock"),
]


@pytest.mark.parametrize("demande, appareil, _action", AVEUGLES)
def test_la_remarque_ne_cache_pas_l_appareil(demande, appareil, _action):
    resolution = resoudre(demande, contexte_reel())
    assert (resolution.statut, resolution.ids) == ("un", [appareil])


@pytest.mark.parametrize("demande, appareil, action", AVEUGLES)
def test_le_plan_juste_du_modele_est_garde(demande, appareil, action):
    propose = plan("commander", [cible(appareil, action)])
    garde = trouver_appareil(propose, demande, contexte_reel())
    assert garde.intention == "commander" and [(c.device_id, c.action) for c in garde.cibles] == [(appareil, action)]


@pytest.mark.parametrize("demande", [
    "Mets le ventilateur du salon en route, ça étouffe",
    "Allume le ventilateur",
    "Éteins le ventilateur de la chambre",
    "Allume la lampe du garage",
    "Allume la lampe 1 et la lampe du garage",
    "Commande-moi une pizza",
])
def test_l_objet_vise_inconnu_reste_introuvable(demande):
    assert resoudre(demande, contexte_reel()).statut == "introuvable"


def test_un_appareil_de_plus_dans_le_plan_que_le_code_ne_trouve_pas_fait_poser_la_question():
    demande = "Éteins la lampe 2, et le ventilateur"
    propose = plan("commander", [cible("lamp_2", "turn_off"), cible("ventilateur", "turn_off")])
    assert trouver_appareil(propose, demande, contexte_reel()).intention == "preciser"


def test_le_deverrouillage_avec_remarque_passe_par_la_garde_et_rien_ne_part_sans_elle(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("front_door", "unlock")]),
                        maison=lambda: maison_banc("base"), reponses=[AIMessage(content="Fait.")],
                        demande="Déverrouille la porte d'entrée, le livreur est devant")
    assert state["plan"]["intention"] == "commander"
    assert len(run.requests) == 1 and run.sent == []
