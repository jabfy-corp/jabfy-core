"""Niveau de réflexion choisi par message, et pensée du modèle (reasoning_content) rendue au fil du flux."""

import asyncio
import sys
from pathlib import Path

import pytest
from jabfy_bus.config import load_config
from langchain_core.messages import AIMessage, AIMessageChunk
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parent))

from app.agent import outils, raisonnement  # noqa: E402
from app.core.action_orchestrator import ActionOrchestrator, Job  # noqa: E402
from app.core.bus_runtime import BusRuntime  # noqa: E402
from app.core.config import DEFAULT_BUS_CONFIG  # noqa: E402
from app.core.run_journal import RunJournal  # noqa: E402
from app.core.run_observer import RunObserver  # noqa: E402
from app.schemas.simulation import ProposalRequest  # noqa: E402
from test_agent_react import ScriptedModel, commander, home  # noqa: E402


@pytest.mark.parametrize("niveau,extra", [
    ("aucune", {"reasoning_effort": "none"}), ("faible", {"thinking_budget_tokens": 64}),
    ("moyenne", {"thinking_budget_tokens": 256}), ("elevee", {}),
])
def test_chaque_niveau_donne_ses_parametres_et_l_emporte_sur_l_environnement(monkeypatch, niveau, extra):
    monkeypatch.setenv("JABFY_REFLEXION", "faible")
    assert outils.creer_modele("qwen4", reflexion=niveau).extra_body == extra


def test_sans_niveau_le_comportement_actuel_reste(monkeypatch):
    monkeypatch.setenv("JABFY_REFLEXION", "faible")
    assert outils.creer_modele("qwen4").extra_body == {"thinking_budget_tokens": 64}
    assert outils.creer_modele("qwen4", reflexion=None).extra_body == {"thinking_budget_tokens": 64}


def test_niveau_inconnu_refuse():
    with pytest.raises(KeyError):
        outils.creer_modele("qwen4", reflexion="max")
    with pytest.raises(ValidationError):
        ProposalRequest(model="m", prompt="p", reflexion="max")
    assert ProposalRequest(model="m", prompt="p", reflexion="moyenne").reflexion == "moyenne"
    assert ProposalRequest(model="m", prompt="p").reflexion is None


def test_le_modele_rend_la_pensee_du_flux():
    vus = []
    modele = outils.creer_modele("qwen4", reflexion="faible")
    assert isinstance(modele, raisonnement.ModeleRaisonnant) and modele.streaming
    jeton = raisonnement.ecouter(vus.append)
    try:
        chunk = {"choices": [{"index": 0, "delta": {"role": "assistant", "reasoning_content": "Je vois la lampe."}}]}
        resultat = modele._convert_chunk_to_generation_chunk(chunk, AIMessageChunk, None)
        suite = {"choices": [{"index": 0, "delta": {"content": "Ok"}}]}
        modele._convert_chunk_to_generation_chunk(suite, AIMessageChunk, None)
    finally:
        raisonnement.arreter(jeton)
    assert vus == ["Je vois la lampe."]
    assert resultat is not None


def test_la_pensee_vient_aussi_du_flux_a_sortie_structuree():
    vus = []
    modele = outils.creer_modele("qwen4")
    jeton = raisonnement.ecouter(vus.append)
    try:
        chunk = {"type": "chunk", "chunk": {"choices": [{"index": 0, "delta": {"reasoning_content": "Ah."}}]}}
        modele._convert_chunk_to_generation_chunk(chunk, AIMessageChunk, None)
    finally:
        raisonnement.arreter(jeton)
    assert vus == ["Ah."]


def test_sans_ecouteur_la_pensee_est_ignoree():
    modele = outils.creer_modele("qwen4")
    chunk = {"choices": [{"index": 0, "delta": {"reasoning_content": "x"}}]}
    assert modele._convert_chunk_to_generation_chunk(chunk, AIMessageChunk, None) is not None


class ModelePensant(ScriptedModel):
    def _generate(self, *args, **kwargs):
        raisonnement.signaler("Je cherche la lampe. ")
        raisonnement.signaler("Elle est dans le salon.")
        return super()._generate(*args, **kwargs)


def lancer(reflexion):
    runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies)
    runtime.execution.register_transport("zigbee", lambda target, payload: None)
    journal = RunJournal()
    journal.attach(runtime.bus)
    observer = RunObserver()
    modele = ModelePensant(responses=[AIMessage(content="Je réfléchis."), commander(("lamp_1", "turn_on")),
                                      AIMessage(content="Fait.")])
    demandes = []

    def fabrique(name, *niveau):
        demandes.append((name, *niveau))
        return modele

    orchestrator = ActionOrchestrator(runtime, journal, fetch_context=home, agent_model=fabrique, observer=observer)
    journal.create("r1", source="prompt", model="m", request="x")
    asyncio.run(orchestrator._run(Job("r1", "m", "Allume le salon", None, reflexion)))
    return observer.events("r1"), demandes


def test_les_evenements_pensee_portent_le_texte_et_le_noeud():
    events, _ = lancer("moyenne")
    pensees = [e for e in events if e["kind"] == "pensee"]
    assert pensees and all(e["noeud"] for e in pensees)
    assert "Je cherche la lampe." in "".join(e["texte"] for e in pensees)
    ordre = [e["kind"] for e in events]
    assert ordre.index("pensee") > ordre.index("debut") and ordre[-1] == "fin"


def test_le_niveau_est_note_au_debut_et_transmis_au_modele():
    events, demandes = lancer("elevee")
    assert [e for e in events if e["kind"] == "debut"][0]["reflexion"] == "elevee"
    assert demandes == [("m", "elevee")]


def test_sans_niveau_la_fabrique_est_appelee_comme_avant():
    events, demandes = lancer(None)
    assert demandes == [("m",)] and [e for e in events if e["kind"] == "debut"][0]["reflexion"] is None
