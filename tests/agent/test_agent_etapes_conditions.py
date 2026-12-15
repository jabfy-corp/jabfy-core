"""« si … alors … sinon … » dans une liste d'étapes : la condition d'une étape porte sur l'état relu juste avant elle,
après les commandes des étapes précédentes, pas sur l'état du début de la demande."""
import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

sys.path.insert(0, str(Path(__file__).parent))
import test_agent_react  # noqa: E402
from test_agent_condition import conditionnee, maison, si  # noqa: E402
from test_agent_plan import ModelePlan, cible, plan  # noqa: E402
from test_agent_react import Run  # noqa: E402

from app.agent.graphe import config_run, construire_graphe  # noqa: E402
from app.agent.reponse import ReponseAgent  # noqa: E402


def dans_le_salon(contexte):
    donnees = contexte.model_dump()
    for d in donnees["devices"]:
        if d["id"] == "lamp_2":
            d["room_id"], d["room_name"] = "salon", "Salon"
    return type(contexte).model_validate(donnees)


def jouer(monkeypatch, cibles, demande, ne_change_pas=(), veilleuse_au_salon=False, **etat):
    """Maison dont l'état suit les commandes réellement envoyées (sauf les appareils de `ne_change_pas`)."""
    monkeypatch.setattr(test_agent_react, "home", lambda: (dans_le_salon if veilleuse_au_salon else (lambda c: c))(maison(**etat)))
    monkeypatch.setattr(test_agent_react, "ScriptedModel", lambda **kw: ModelePlan(plan=plan("commander", cibles), **kw))
    run = Run([])
    run.model.responses = [AIMessage(content="Je réfléchis.")]
    courants = {d.id: dict(d.state) for d in run.context.devices}

    def transport(target, payload):
        run.sent.append(target)
        identifiant = target.split("sim_maison_")[1].removesuffix("/set")
        if identifiant not in ne_change_pas and isinstance(payload, dict) and "state" in payload:
            courants[identifiant]["state"] = payload["state"]

    run.runtime.execution.register_transport("zigbee", transport)

    def contexte_courant():
        donnees = run.context.model_dump()
        for d in donnees["devices"]:
            d["state"] = courants[d["id"]]
        return type(run.context).model_validate(donnees)

    run.graph = construire_graphe(run.model, run.runtime.bus, run.context, test_agent_react.InMemorySaver(),
                                  journal=run.journal, contexte_courant=contexte_courant, garde=run.runtime.guard)
    import asyncio
    from langchain_core.messages import HumanMessage
    state = asyncio.run(run.graph.ainvoke({"messages": [HumanMessage(demande)]}, config_run("run")))
    return run, state, ReponseAgent.model_validate(state["reponse"])


LAMPE = "lamp_1"
VEILLEUSE = "lamp_2"


def test_la_condition_porte_sur_l_etat_d_apres_la_commande_precedente_branche_alors(monkeypatch):
    run, state, reponse = jouer(
        monkeypatch, [cible(LAMPE, "turn_on"), conditionnee(VEILLEUSE, "turn_off", si(LAMPE, "egal", "ON"))],
        "Allume la lampe du salon puis, si elle est allumée, éteins la veilleuse")
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set", "zigbee2mqtt/sim_maison_lamp_2/set"]
    assert reponse.statut == "fait"


def test_la_condition_porte_sur_l_etat_d_apres_la_commande_precedente_branche_sinon(monkeypatch):
    run, state, reponse = jouer(
        monkeypatch, [cible(LAMPE, "turn_on"), conditionnee(VEILLEUSE, "turn_off", si(LAMPE, "egal", "ON"))],
        "Allume la lampe du salon puis, si elle est allumée, éteins la veilleuse", ne_change_pas=(LAMPE,))
    assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]
    assert "Non tentée" in reponse.message and "éteinte" in reponse.message


def test_une_branche_sinon_sur_une_valeur_lue_en_debut_de_demande(monkeypatch):
    for temperature in (25, 19):
        cibles = [cible("thermostat_salon", "lire_etat"),
                  conditionnee(LAMPE, "turn_off", si("thermostat_salon", "superieur", "22")),
                  conditionnee(LAMPE, "turn_on", si("thermostat_salon", "inferieur", "22"))]
        run, state, reponse = jouer(monkeypatch, cibles, "Si le thermostat indique plus de 22 °C, éteins la lampe du salon, "
                                    "sinon allume la lampe du salon", temperature=temperature)
        assert run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]


def test_le_panneau_dit_la_branche_prise_et_la_valeur_lue(monkeypatch):
    run, state, reponse = jouer(
        monkeypatch, [cible(LAMPE, "turn_on"), conditionnee(VEILLEUSE, "turn_off", si(LAMPE, "egal", "ON"))],
        "Allume la lampe du salon puis, si elle est allumée, éteins la veilleuse")
    conditions = [e for e in state["etapes"] if e["type"] == "condition"]
    assert [(e["numero"], e["total"], e["branche"], e["lu"]) for e in conditions] == [(2, 2, "prise", "allumée")]


def test_la_condition_attend_la_commande_meme_si_le_modele_l_a_ecrite_avant(monkeypatch):
    run, state, reponse = jouer(
        monkeypatch, [conditionnee(VEILLEUSE, "turn_off", si(LAMPE, "egal", "ON")), cible(LAMPE, "turn_on")],
        "Allume la lampe du salon puis, si elle est allumée, éteins la veilleuse")
    assert sorted(run.sent) == ["zigbee2mqtt/sim_maison_lamp_1/set", "zigbee2mqtt/sim_maison_lamp_2/set"]
