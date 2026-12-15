"""Un ordre que la recherche d'appareil classe en remarque et que rien ne traite est dit à l'habitant par une phrase
fixe qui le cite ; une simple remarque (« je mate un film ») n'est pas citée."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from langchain_core.messages import AIMessage
from test_agent_plan import cible, lancer, plan
from test_agent_trouver_rejeu import contexte_reel

from app.agent.reponse import ReponseAgent
from app.agent.trouver import trouver_appareil
from bench.agent.maison import maison as maison_banc

IGNORES = [
    ("Éteins la lampe 2 et ouvre la fenêtre", "lamp_2", "turn_off", ["ouvre la fenêtre"]),
    ("Allume la lampe 1, commande une pizza", "lamp_1", "turn_on", ["commande une pizza"]),
]
REMARQUES = [
    ("eteins la lampe 2 du salon, je mate un film", "lamp_2", "turn_off"),
    ("Déverrouille la porte d'entrée, le livreur est devant", "front_door", "unlock"),
    ("Lance la machine à café stp, j'ai besoin d'un petit noir", "prise_cafe", "turn_on"),
    ("Allume la lampe 1, il fait sombre dans la véranda", "lamp_1", "turn_on"),
]


@pytest.mark.parametrize("demande, appareil, action, ignores", IGNORES)
def test_un_ordre_sans_appareil_est_garde_comme_ignore(demande, appareil, action, ignores):
    trouve = trouver_appareil(plan("commander", [cible(appareil, action)]), demande, contexte_reel())
    assert trouve.intention == "commander" and trouve.ignores == ignores


@pytest.mark.parametrize("demande, appareil, action", REMARQUES)
def test_une_remarque_qui_n_est_pas_un_ordre_n_est_pas_ignoree(demande, appareil, action):
    trouve = trouver_appareil(plan("commander", [cible(appareil, action)]), demande, contexte_reel())
    assert trouve.ignores == []


def test_la_reponse_dit_ce_qui_n_a_pas_ete_fait(monkeypatch):
    run, state = lancer(monkeypatch, plan("commander", [cible("lamp_2", "turn_off")]),
                        maison=lambda: maison_banc("base"), demande="Éteins la lampe 2 et ouvre la fenêtre")
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert [r.command["action"] for r in run.requests] == ["turn_off"]
    assert "Je n'ai rien fait pour : « ouvre la fenêtre »." in reponse.message
    assert "Je n'ai rien fait pour" in state["messages"][-1].content


def test_une_remarque_n_ajoute_rien_a_la_reponse(monkeypatch):
    _, state = lancer(monkeypatch, plan("commander", [cible("lamp_2", "turn_off")]),
                      maison=lambda: maison_banc("base"), reponses=[AIMessage(content="Fait.")],
                        demande="eteins la lampe 2 du salon, je mate un film")
    assert "Je n'ai rien fait" not in ReponseAgent.model_validate(state["reponse"]).message
