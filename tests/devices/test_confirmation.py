"""Droit « confirmer » : l'agent pose la question, rien ne part avant le « oui » de l'habitant."""

import asyncio
import json
import sys
from pathlib import Path

from jabfy_bus.config import load_config
from jabfy_bus.core.message import Entity, new_message
from jabfy_bus.core.types import MessageType, TrustLevel
from langchain_core.messages import AIMessage

sys.path.insert(0, str(Path(__file__).parents[1] / "agent"))

from app.core.action_orchestrator import ActionOrchestrator, Job  # noqa: E402
from app.core.bus_runtime import BusRuntime  # noqa: E402
from app.core.config import DEFAULT_BUS_CONFIG  # noqa: E402
from app.core.guard import SOURCE  # noqa: E402
from app.core.run_journal import RunJournal  # noqa: E402
from test_agent_react import ScriptedModel, commander  # noqa: E402
from test_fiche_appareil import TOUT_AUTONOME, commander_avec_params, ecrire, home  # noqa: E402

ROUGE = {"color": {"r": 255, "g": 0, "b": 0}}
BLEU = {"color": {"r": 0, "g": 0, "b": 255}}
CONFIRMER_COULEUR = {**TOUT_AUTONOME, "set_color": "confirmer"}


class Conversation:
    def __init__(self, dossier, *reponses):
        self.runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies, fiches_dir=dossier)
        self.envoyes = []
        self.runtime.execution.register_transport("zigbee", lambda cible, charge: self.envoyes.append((cible, charge)))
        self.journal = RunJournal()
        self.journal.attach(self.runtime.bus)
        self.modele = ScriptedModel(responses=[*reponses])
        self.orchestrateur = ActionOrchestrator(self.runtime, self.journal, fetch_context=home,
                                                agent_model=lambda nom: self.modele)
        self.tours = 0

    def dire(self, texte, conversation="conv"):
        self.tours += 1
        run_id = f"r{self.tours}"
        self.journal.create(run_id, source="prompt", model="m", request=texte)
        asyncio.run(self.orchestrateur._run(Job(run_id, "m", texte, conversation)))
        return self.journal.get(run_id)


def rouge():
    return [AIMessage(content="Je réfléchis."), commander_avec_params("set_color", ROUGE)]


def test_confirmer_sans_confirmation_n_envoie_rien_et_pose_la_question(tmp_path):
    conversation = Conversation(ecrire(tmp_path, CONFIRMER_COULEUR), *rouge())
    run = conversation.dire("Mets la LED en rouge")
    assert conversation.envoyes == []
    assert run["steps"][0]["status"] == "rejected"
    assert conversation.runtime.verification.decisions[-1].policy == "guard:CONFIRMATION_REQUIRED"
    assert run["reponse"]["statut"] == "question"
    assert "oui" in run["reponse"]["question"].lower() and "rouge" in run["reponse"]["question"].lower()


def test_oui_envoie_la_meme_commande(tmp_path):
    conversation = Conversation(ecrire(tmp_path, CONFIRMER_COULEUR), *rouge())
    conversation.dire("Mets la LED en rouge")
    run = conversation.dire("oui")
    assert [cible for cible, _ in conversation.envoyes] == ["zigbee2mqtt/sim_maison_salon_rgb/set"]
    assert json.loads(json.dumps(conversation.envoyes[0][1]))["color"] == {"r": 255, "g": 0, "b": 0}
    assert run["steps"][0]["status"] == "executed" and run["steps"][0]["params"] == ROUGE
    assert run["reponse"]["statut"] == "fait"
    print("JOURNAL:", json.dumps([
        {"run": r, "status": s["status"], "reason": s.get("reason"), "params": s["params"]}
        for r in ("r1", "r2") for s in conversation.journal.get(r)["steps"]]))


def test_non_n_envoie_rien(tmp_path):
    conversation = Conversation(ecrire(tmp_path, CONFIRMER_COULEUR), *rouge())
    conversation.dire("Mets la LED en rouge")
    run = conversation.dire("non")
    assert conversation.envoyes == [] and run["steps"] == []
    assert conversation.dire("oui")["steps"] == [] and conversation.envoyes == []


def test_une_autre_commande_annule_la_confirmation(tmp_path):
    autre = [AIMessage(content="Je réfléchis."), commander(("salon_rgb", "toggle")), AIMessage(content="Fait.")]
    conversation = Conversation(ecrire(tmp_path, CONFIRMER_COULEUR), *rouge(), *autre)
    conversation.dire("Mets la LED en rouge")
    conversation.dire("Inverse la lampe")
    assert len(conversation.envoyes) == 1 and "color" not in conversation.envoyes[0][1]
    assert conversation.dire("oui")["steps"] == [] and len(conversation.envoyes) == 1


def test_oui_ne_sert_qu_une_fois(tmp_path):
    conversation = Conversation(ecrire(tmp_path, CONFIRMER_COULEUR), *rouge())
    conversation.dire("Mets la LED en rouge")
    conversation.dire("oui")
    conversation.dire("oui")
    assert len(conversation.envoyes) == 1


def requete(runtime, params):
    return new_message(
        MessageType.COMMAND_REQUESTED, adapter=SOURCE, protocol="internal", trust_level=TrustLevel.INTERNAL,
        correlation_id="x", entity=Entity(id="switch.sim_maison_salon_rgb_state", domain="switch", location="salon"),
        command={"action": "set_color", "params": params, "protocol": "zigbee",
                 "target": "zigbee2mqtt/sim_maison_salon_rgb"},
        raw={"run_id": "x", "device_id": "salon_rgb", "conversation_id": "conv"})


def test_commande_modifiee_apres_la_question_est_refusee(tmp_path):
    runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies, fiches_dir=ecrire(tmp_path, CONFIRMER_COULEUR))
    runtime.register_inventory(home())
    assert runtime.guard(requete(runtime, ROUGE)).policy == "guard:CONFIRMATION_REQUIRED"
    assert runtime.guard.confirmer("conv", "salon_rgb", "set_color")
    decision = runtime.guard(requete(runtime, BLEU))
    assert decision.status == "rejected" and decision.policy == "guard:INVALID_CONFIRMATION"


def test_confirmation_sans_question_ne_fait_rien(tmp_path):
    runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies, fiches_dir=ecrire(tmp_path, CONFIRMER_COULEUR))
    runtime.register_inventory(home())
    assert runtime.guard.confirmer("conv", "salon_rgb", "set_color") is False
    assert runtime.guard(requete(runtime, ROUGE)).policy == "guard:CONFIRMATION_REQUIRED"


def test_la_question_montre_ce_qui_sera_envoye_pas_la_demande(tmp_path):
    conversation = Conversation(ecrire(tmp_path, CONFIRMER_COULEUR), AIMessage(content="Je réfléchis."),
                                commander_avec_params("set_color", BLEU))
    question = conversation.dire("Mets la LED en rouge")["reponse"]["question"].lower()
    assert "couleur" in question and "« ampoule »" in question
    assert "bleu" in question and "(0, 0, 255)" in question
    assert "rouge" not in question and "oui" in question


def test_un_oui_d_une_autre_conversation_n_envoie_rien(tmp_path):
    conversation = Conversation(ecrire(tmp_path, CONFIRMER_COULEUR), *rouge(), AIMessage(content="Je ne sais pas."))
    conversation.dire("Mets la LED en rouge")
    conversation.dire("oui", conversation="autre")
    assert conversation.envoyes == []
