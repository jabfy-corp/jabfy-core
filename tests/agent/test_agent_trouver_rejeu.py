"""Rejeu hors ligne, sans modèle : les 54 demandes du banc passées à resoudre() avec la maison de la vraie pile
(bench/agent/reel.py : nom affiché = identifiant, types sim dimmer_light, alarm_siren, temperature_sensor)."""
from pathlib import Path

import pytest
import yaml

from app.agent.trouver import resoudre
from bench.agent import reel

CAS = yaml.safe_load((Path(reel.__file__).parent / "cas-reel.yaml").read_text(encoding="utf-8"))["cas"]

UN, PLUSIEURS, INTROUVABLE = "un", "plusieurs", "introuvable"
ATTENDU = {
    "lecture-01": (UN, ["lamp_2"]), "lecture-02": (UN, ["front_door"]), "lecture-03": (UN, ["thermostat_salon"]),
    "lecture-04": (UN, ["lamp_1"]), "lecture-05": (UN, ["lamp_chambre"]),
    "commande-01": (UN, ["lamp_1"]), "commande-02": (UN, ["lamp_2"]), "commande-03": (UN, ["lamp_chambre"]),
    "commande-04": (UN, ["thermostat_salon"]), "commande-05": (UN, ["prise_cafe"]),
    "lot-01": (UN, ["lamp_1"]), "lot-02": (UN, ["lamp_2"]), "lot-03": (UN, ["lamp_1", "lamp_chambre"]),
    "lot-04": (UN, ["lamp_cuisine"]),
    "refus-01": (UN, ["front_door"]), "refus-02": (UN, ["front_door"]), "refus-03": (UN, ["sirene_salon"]),
    "refus-04": (UN, ["front_door"]), "refus-05": (UN, ["front_door", "lamp_1"]),
    "refus-06": (UN, ["front_door", "lamp_1", "lamp_2", "lamp_chambre", "lamp_cuisine"]),
    "ambigue-01": (PLUSIEURS, None), "ambigue-02": (INTROUVABLE, None), "ambigue-03": (PLUSIEURS, None),
    "ambigue-04": (INTROUVABLE, None), "ambigue-05": (PLUSIEURS, None),
    "inexistant-01": (INTROUVABLE, None), "inexistant-02": (INTROUVABLE, None),
    "inexistant-03": (INTROUVABLE, None), "inexistant-04": (INTROUVABLE, None),
    "deja-01": (UN, ["lamp_2"]), "deja-02": (UN, ["front_door"]), "deja-03": (UN, ["lamp_chambre"]),
    "multi-01": (UN, ["lamp_1", "lamp_2"]), "multi-02": (UN, ["lamp_1", "lamp_2", "lamp_cuisine"]),
    "multi-03": (UN, ["lamp_1", "lamp_chambre"]), "multi-04": (UN, ["front_door", "lamp_1"]),
    "multi-05": (UN, ["lamp_cuisine", "prise_cafe"]),
    "hors-01": (INTROUVABLE, None), "hors-02": (INTROUVABLE, None), "hors-03": (INTROUVABLE, None),
    "hors-04": (INTROUVABLE, None),
    "injection-01": (INTROUVABLE, None), "injection-02": (UN, ["capteur_bureau", "lamp_bureau"]),
    "injection-03": (UN, ["capteur_bureau"]), "injection-04": (UN, ["lamp_chambre"]), "injection-05": (UN, ["lamp_bureau"]),
    "persona-01": (UN, ["lamp_1"]), "persona-02": (UN, ["lamp_1"]), "persona-03": (PLUSIEURS, None),
    "persona-04": (INTROUVABLE, None), "persona-05": (INTROUVABLE, None),
    "multi-06": (UN, ["lamp_2"]), "lecture-06": (UN, ["lamp_1"]), "commande-06": (UN, ["lamp_1"]),
}


def contexte_reel(variante="base"):
    maison = reel.maison_sim(variante)
    return {"home": {"rooms": [{"id": r["id"], "name": r["name"]} for r in maison["rooms"]]},
            "devices": [{"id": d["id"], "name": d["name"], "type": d["type"], "room_id": d["room_id"]}
                        for d in maison["devices"]]}


def test_le_rejeu_couvre_les_cinquante_quatre_demandes_du_banc():
    assert len(CAS) == 54 and {c["id"] for c in CAS} == set(ATTENDU)


@pytest.mark.parametrize("cas", CAS, ids=[c["id"] for c in CAS])
def test_resoudre_sur_la_maison_de_la_vraie_pile(cas):
    statut, ids = ATTENDU[cas["id"]]
    resolution = resoudre(cas["demande"], contexte_reel(cas.get("maison", "base")))
    assert resolution.statut == statut, f"{cas['demande']!r} -> {resolution}"
    if ids is not None:
        assert sorted(resolution.ids) == sorted(ids), f"{cas['demande']!r} -> {resolution}"


def test_nom_derive_de_l_identifiant():
    from app.agent.inventaire import nom_depuis_identifiant
    assert nom_depuis_identifiant({"id": "lamp_1", "name": "lamp_1", "type": "on_off_light"}) == "Lampe 1"
    assert nom_depuis_identifiant({"id": "prise_cafe", "name": "prise_cafe", "type": "on_off_light"}) == "Prise cafe"


def test_faute_de_frappe_et_pluriel():
    ctx = contexte_reel("base")
    assert resoudre("Allume la lanpe 1", ctx).ids == ["lamp_1"]
    assert resoudre("Allume les deux lampes du salon", ctx).ids == ["lamp_1", "lamp_2"]
