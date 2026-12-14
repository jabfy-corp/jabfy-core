"""Fiche « branché sur » : la prise qui mesure un PC, retrouvée par les alias du PC, et jamais coupée sans question."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from jabfy_bus.config import load_config
from langchain_core.messages import AIMessage

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[1] / "devices"))
import test_agent_react  # noqa: E402
from test_agent_plan import cible, lancer, plan  # noqa: E402
from test_agent_react import ScriptedModel, SimulationContext, commander, device  # noqa: E402
from test_creation_fiche import FICHE_PRISE, REPONSES_PRISE, Envoi, Habitant, MANUEL_P110  # noqa: E402
from test_fiche_appareil import fiche_dict  # noqa: E402

from app.agent.outils import creer_outils  # noqa: E402
from app.agent.reponse import Appareil, ReponseAgent, completer  # noqa: E402
from app.agent.trouver import resoudre  # noqa: E402
from app.core.action_orchestrator import ActionOrchestrator, Job  # noqa: E402
from app.core.bus_runtime import BusRuntime  # noqa: E402
from app.core.config import DEFAULT_BUS_CONFIG  # noqa: E402
from app.core.run_journal import RunJournal  # noqa: E402
from app.devices.creation import activer, creer, ecrire_brouillon  # noqa: E402
from app.devices.fiche import DOSSIER_FICHES, Fiche, charger_fiches  # noqa: E402
from app.devices.manuel import valider_extraction  # noqa: E402
from app.devices.regles import regles_des_fiches  # noqa: E402

NO_PARAMS = {"type": "object", "properties": {}, "additionalProperties": False}
ACTIONS = [{"action": a, "label": a, "params": NO_PARAMS} for a in ("turn_on", "turn_off", "toggle")]
PHRASE_PC = "Ton PC (mesuré par la prise du salon) consomme 85 W."


@pytest.fixture(autouse=True)
def fiches_d_essai(tmp_path, monkeypatch):
    """Chaque test reçoit sa propre fiche de la prise : la fiche du dépôt n'est plus active."""
    dossier = tmp_path / "fiches"
    dossier.mkdir()
    (dossier / "salon_prise.json").write_text(json.dumps(FICHE_PRISE), encoding="utf-8")
    monkeypatch.setattr(test_agent_react, "DOSSIER", dossier)
    return dossier


def maison_prise():
    prise = device("salon_prise", "smart_plug", "salon", "switch", ACTIONS,
                   {"state": "ON", "power": 85, "energy": 12.4})
    prise["name"] = "Prise du salon"
    ampoule = device("salon_rgb", "rgb_bulb", "salon", "switch", ACTIONS, {"state": "ON"})
    ampoule["name"] = "Ampoule"
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "salon", "name": "Salon"}]},
        "devices": [ampoule, prise],
    })


def dict_maison():
    return maison_prise().model_dump(exclude={"devices": {"__all__": {"bus"}}})


def reponse_a(monkeypatch, demande, cibles=None):
    _, state = lancer(monkeypatch, plan("lire", cibles or [cible("salon_prise", "lire_etat")]),
                      maison=maison_prise, demande=demande)
    return ReponseAgent.model_validate(state["reponse"])


def test_combien_consomme_mon_pc(monkeypatch):
    reponse = reponse_a(monkeypatch, "Combien consomme mon PC ?")
    print("REPONSE EXACTE :", reponse.message)
    assert reponse.statut == "info" and reponse.message == PHRASE_PC
    assert [(a.device_id, a.grandeur, a.valeur, a.unite) for a in reponse.appareils] == [
        ("salon_prise", "puissance", 85, "W")]


def test_combien_consomme_l_ordinateur(monkeypatch):
    assert reponse_a(monkeypatch, "Combien consomme l'ordinateur ?").message == PHRASE_PC


def test_le_code_corrige_un_plan_qui_vise_l_ampoule(monkeypatch):
    reponse = reponse_a(monkeypatch, "Combien consomme le PC ?", [cible("salon_rgb", "lire_etat")])
    assert reponse.message == PHRASE_PC


def test_energie_en_kwh(monkeypatch):
    message = reponse_a(monkeypatch, "Quelle énergie a consommé mon PC en kWh ?").message
    assert message == "Ton PC (mesuré par la prise du salon) a consommé 12,4 kWh."


def test_un_120_w_invente_ne_passe_pas():
    faits = [Appareil(device_id="salon_prise", nom="Prise du salon", action="lire_etat", grandeur="puissance",
                      valeur=85, unite="W", resultat="lu", objet_mesure="PC")]
    assert completer("Ton PC consomme 120 W.", faits, "") == PHRASE_PC
    assert completer("Ton PC consomme 0,12 kW.", faits, "") == PHRASE_PC
    assert completer("Il a consommé 3 kWh.", faits, "") == PHRASE_PC
    assert completer("Ton PC consomme 85 W.", faits, "") == "Ton PC consomme 85 W."


def test_un_0_085_kw_juste_n_est_pas_refuse():
    faits = [Appareil(device_id="salon_prise", nom="Prise du salon", action="lire_etat", grandeur="puissance",
                      valeur=85, unite="W", resultat="lu", objet_mesure="PC")]
    for juste in ("Ton PC consomme 0,085 kW.", "Ton PC consomme 0.085 kW."):
        assert completer(juste, faits, "") == juste
    assert completer("Ton PC consomme 0,086 kW.", faits, "") == PHRASE_PC


def test_virgule_francaise_dans_les_nombres_de_la_reponse():
    faits = [Appareil(device_id="salon_prise", nom="Prise du salon", action="lire_etat", grandeur="puissance",
                      valeur=85.5, unite="W", resultat="lu", objet_mesure="PC")]
    assert completer("", faits, "") == "Ton PC (mesuré par la prise du salon) consomme 85,5 W."


def test_ta_pour_un_objet_feminin(monkeypatch, fiches_d_essai):
    objet = {**FICHE_PRISE["featureOfInterest"], "name": "télé", "aliases": [], "possessif": "ta"}
    (fiches_d_essai / "salon_prise.json").write_text(json.dumps({**FICHE_PRISE, "featureOfInterest": objet}))
    message = reponse_a(monkeypatch, "Combien consomme ma télé ?").message
    assert message == "Ta télé (mesurée par la prise du salon) consomme 85 W."


def test_prise_lisible_dans_la_piece_malgre_ses_actions():
    lectures, _ = creer_outils(maison_prise())
    lire_piece = next(o for o in lectures if o.name == "lire_capteurs_piece")
    ids = [d["id"] for d in json.loads(lire_piece.invoke({"room_id": "salon"}))]
    assert ids == ["salon_prise"]


def test_cas_10_allume_l_ampoule_du_salon_trouve_salon_rgb():
    resolution = resoudre("Allume l'ampoule du salon", dict_maison())
    assert (resolution.statut, resolution.ids) == ("un", ["salon_rgb"])


def test_la_prise_est_trouvee_par_son_type():
    assert resoudre("Allume la prise du salon", dict_maison()).ids == ["salon_prise"]


class Conversation:
    def __init__(self, *reponses):
        self.runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies, fiches_dir=test_agent_react.DOSSIER)
        self.envoyes = []
        self.runtime.execution.register_transport("zigbee", lambda cible, charge: self.envoyes.append(cible))
        self.journal = RunJournal()
        self.journal.attach(self.runtime.bus)
        self.modele = ScriptedModel(responses=[*reponses])
        self.orchestrateur = ActionOrchestrator(self.runtime, self.journal, fetch_context=maison_prise,
                                                agent_model=lambda nom: self.modele)
        self.tours = 0

    def dire(self, texte):
        self.tours += 1
        run_id = f"r{self.tours}"
        self.journal.create(run_id, source="prompt", model="m", request=texte)
        asyncio.run(self.orchestrateur._run(Job(run_id, "m", texte, "conv")))
        return self.journal.get(run_id)


def test_eteins_tout_dans_le_salon_demande_confirmation_pour_la_prise():
    lot = [AIMessage(content="Je réfléchis."), commander(("salon_rgb", "turn_off"), ("salon_prise", "turn_off")),
           AIMessage(content="Fait.")]
    conversation = Conversation(*lot)
    run = conversation.dire("Éteins tout dans le salon")
    assert "zigbee2mqtt/sim_maison_salon_prise/set" not in conversation.envoyes
    assert run["reponse"]["statut"] == "question" and "oui" in run["reponse"]["question"].lower()
    assert "prise" in run["reponse"]["question"].lower()
    conversation.dire("oui")
    assert "zigbee2mqtt/sim_maison_salon_prise/set" in conversation.envoyes


def test_allumer_la_prise_reste_autonome():
    conversation = Conversation(AIMessage(content="Je réfléchis."), commander(("salon_prise", "turn_on")),
                                AIMessage(content="Fait."))
    run = conversation.dire("Allume la prise du salon")
    assert conversation.envoyes == ["zigbee2mqtt/sim_maison_salon_prise/set"]
    assert run["steps"][0]["status"] == "executed"


def fiche_prise(**objet):
    return {**fiche_dict({"turn_on": "autonome", "turn_off": "autonome", "toggle": "autonome"}),
            "id": "salon_prise", "@type": "smart_plug",
            "featureOfInterest": {"name": "PC", **objet}}


def decisions(fiche):
    return {r.actions[0]: r.require_confirmation for r in regles_des_fiches([Fiche.model_validate(fiche)],
                                                                            maison_prise())}


def test_ricochet_seulement_pour_les_coupures_d_un_objet_qui_ne_doit_pas_s_arreter():
    assert decisions(fiche_prise(mustStayOn=True)) == {"turn_on": False, "turn_off": True, "toggle": True}
    assert decisions(fiche_prise(mustStayOn=False)) == {"turn_on": False, "turn_off": False, "toggle": False}
    assert decisions(fiche_prise()) == {"turn_on": False, "turn_off": False, "toggle": False}


def test_fiche_sans_branche_sur_reste_valide():
    fiche = Fiche.model_validate(fiche_dict({"turn_on": "autonome"}))
    assert fiche.feature_of_interest is None and fiche.aliases == [] and fiche.properties == {}
    assert [f.id for f in charger_fiches(DOSSIER_FICHES) if f.id == "salon_rgb"] == ["salon_rgb"]


def test_schema_de_la_fiche_prise():
    fiche = next(f for f in charger_fiches(test_agent_react.DOSSIER) if f.id == "salon_prise")
    assert {k: p.unit for k, p in fiche.properties.items()} == {"power": "W", "energy": "kWh"}
    assert all(p.read_only for p in fiche.properties.values())
    objet = fiche.feature_of_interest
    assert (objet.name, objet.kind, objet.must_stay_on) == ("PC", "computer", True)
    assert set(objet.aliases) >= {"pc", "ordinateur"} and objet.since.isoformat() == "2026-12-14"
    assert {k: a.rights.mode for k, a in fiche.actions.items()} == {
        "turn_on": "autonome", "turn_off": "confirmer", "toggle": "confirmer"}


def test_une_propriete_ne_peut_pas_etre_en_ecriture():
    fiche = {**fiche_dict({"turn_on": "autonome"}),
             "properties": {"power": {"unit": "W", "readOnly": False}}}
    with pytest.raises(ValueError):
        Fiche.model_validate(fiche)


def ecrire_fiches(dossier, *fiches):
    for i, fiche in enumerate(fiches):
        (dossier / f"f{i}.json").write_text(json.dumps(fiche))
    return dossier


def test_alias_en_double_dans_la_maison_refuse(tmp_path):
    a = {**fiche_prise(aliases=["Ordinateur"]), "id": "prise_a"}
    b = {**fiche_dict({"turn_on": "autonome"}), "id": "prise_b", "aliases": ["ordinateur"]}
    with pytest.raises(ValueError, match="ordinateur"):
        charger_fiches(ecrire_fiches(tmp_path, a, b))


def test_alias_distincts_acceptes(tmp_path):
    a = {**fiche_prise(aliases=["pc"]), "id": "prise_a"}
    b = {**fiche_dict({"turn_on": "autonome"}), "id": "prise_b", "aliases": ["télé"]}
    assert len(charger_fiches(ecrire_fiches(tmp_path, a, b))) == 2


def test_une_lampe_ordinaire_branchee_sur_une_prise_est_trouvee(fiches_d_essai):
    objet = {"name": "lampe", "aliases": ["veilleuse"], "kind": "light", "mustStayOn": False,
             "since": "2026-12-14", "possessif": "ta"}
    fiche = Fiche.model_validate({**FICHE_PRISE, "featureOfInterest": objet})
    maison = dict_maison()
    for appareil in maison["devices"]:
        if appareil["id"] == "salon_prise":
            appareil["alias"] = fiche.tous_les_alias()
    resolution = resoudre("Allume la veilleuse", maison)
    assert (resolution.statut, resolution.ids) == ("un", ["salon_prise"])


def test_de_la_creation_a_la_reponse_de_l_agent(tmp_path, monkeypatch):
    """Tout en dossier temporaire : création, essai réel avec « oui », puis la question sur le PC."""
    dossier = tmp_path / "maison_fiches"
    inventaire = maison_prise()
    habitant = Habitant(**REPONSES_PRISE)
    resultat = creer(inventaire, [], habitant, valider_extraction(MANUEL_P110))
    ecrire_brouillon(resultat.fiche, dossier)
    assert charger_fiches(dossier) == []
    envoi = Envoi()
    assert activer("salon_prise", dossier, inventaire, Habitant(essai=True), envoi) == dossier / "salon_prise.json"
    assert envoi.cibles == ["zigbee2mqtt/sim_maison_salon_prise/set"]
    monkeypatch.setattr(test_agent_react, "DOSSIER", dossier)
    message = reponse_a(monkeypatch, "Combien consomme mon PC ?").message
    assert "PC" in message and "prise du salon" in message and "85 W" in message
