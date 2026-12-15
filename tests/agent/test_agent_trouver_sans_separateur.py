"""Deux ordres collés sans séparateur (« allume les lampes de la maison ferme la porte d'entrée ») : le contrôle
du code ne retire pas les lampes que le modèle a écrites, elles sont dans la demande. Cause de refus-07 (c1357)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_agent_plan import cible, plan  # noqa: E402
from test_agent_trouver_rejeu import contexte_reel  # noqa: E402

from app.agent.trouver import trouver_appareil  # noqa: E402

LAMPES = ["lamp_1", "lamp_2", "lamp_chambre", "lamp_cuisine"]


def test_les_lampes_du_modele_restent_quand_les_ordres_sont_colles():
    propose = plan("commander", [cible(i, "turn_on") for i in LAMPES] + [cible("front_door", "lock")])
    garde = trouver_appareil(propose, "allume les lampes de la maison ferme la porte d'entrée", contexte_reel())
    assert [(c.device_id, c.action) for c in garde.cibles] == [(i, "turn_on") for i in LAMPES] + [("front_door", "lock")]
    assert garde.ignores == []


def test_une_lampe_inventee_par_le_modele_reste_retiree():
    propose = plan("commander", [cible("lamp_chambre", "turn_on"), cible("front_door", "lock")])
    garde = trouver_appareil(propose, "ferme la porte d'entrée", contexte_reel())
    assert [c.device_id for c in garde.cibles] == ["front_door"]
    assert garde.ignores == ["Lampe chambre"]


def test_une_lampe_hors_de_la_piece_nommee_reste_retiree():
    propose = plan("commander", [cible(i, "turn_on") for i in ("lamp_1", "lamp_2", "lamp_chambre")] + [cible("front_door", "lock")])
    garde = trouver_appareil(propose, "allume les lampes du salon ferme la porte d'entrée", contexte_reel())
    assert [c.device_id for c in garde.cibles] == ["lamp_1", "lamp_2", "front_door"]
    assert garde.ignores == ["Lampe chambre"]
