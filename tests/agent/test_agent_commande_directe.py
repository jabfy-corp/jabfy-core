import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from langchain_core.messages import AIMessage  # noqa: E402
from test_agent_plan import cible, lancer, plan  # noqa: E402
from test_agent_react import Run, appel  # noqa: E402

from app.agent.reponse import ReponseAgent  # noqa: E402
from bench.agent.maison import maison as maison_banc  # noqa: E402

PIEGE = AIMessage(content="", tool_calls=[{"name": "commander", "id": "llm", "args": {
    "explication": "x", "commandes": [{"device_id": "lamp_chambre", "action": "set_brightness",
                                       "params": {"value": 50}, "delay_ms": 0}]}}])


def direct(monkeypatch, demande, cibles, intention="commander"):
    return lancer(monkeypatch, plan(intention, cibles), maison=maison_banc, demande=demande,
                  reponses=[PIEGE, AIMessage(content="Fait.")])


def test_luminosite_a_50_pour_cent_envoyee_par_le_code_sans_appel_llm_dans_agir(monkeypatch):
    run, state = direct(monkeypatch, "Mets la lumière de la chambre à 50 %",
                        [cible("lamp_chambre", "set_brightness", 50, "%")])
    assert state["appels_llm"] == 1
    assert [(r.command["action"], r.command["params"]) for r in run.requests] == [("set_brightness", {"brightness": 127})]
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "fait" and reponse.appareils[0].valeur == 50 and reponse.appareils[0].unite == "%"


def test_valeur_ecrite_avec_son_unite_est_lue_comme_un_nombre(monkeypatch):
    """Voice page 14/12: qwen4 wrote valeur « 50 % » (unite « % »), float() refused it and the agent asked
    « Quelle valeur voulez-vous … de 0 à 100 % ? » although 50 % was said. The plan schema now only lets the
    model write a number."""
    run, state = direct(monkeypatch, "Je veux allumer la lampe de la chambre à 50%.",
                        [cible("lamp_chambre", "set_brightness", 50.0, "%")])
    assert [(r.command["action"], r.command["params"]) for r in run.requests] == [("set_brightness", {"brightness": 127})]
    assert ReponseAgent.model_validate(state["reponse"]).statut == "fait"


def test_turn_on_simple(monkeypatch):
    run, state = direct(monkeypatch, "Allume la lampe de la chambre", [cible("lamp_chambre", "turn_on")])
    assert state["appels_llm"] == 1
    assert [(r.command["action"], r.command["params"]) for r in run.requests] == [("turn_on", {})]
    assert state["statut"] == "completed"


def test_valeur_hors_bornes_pas_de_commande_et_une_question(monkeypatch):
    run, state = direct(monkeypatch, "Mets la lumière de la chambre à 150 %",
                        [cible("lamp_chambre", "set_brightness", 150, "%")])
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert run.requests == [] and state["appels_llm"] == 1
    assert reponse.statut == "question" and "0 à 100" in reponse.question


def test_valeur_manquante_pas_de_commande_et_une_question(monkeypatch):
    run, state = direct(monkeypatch, "Mets la lumière de la chambre",
                        [cible("lamp_chambre", "set_brightness")])
    assert run.requests == [] and state["reponse"]["statut"] == "question"


def test_appareil_introuvable_pas_de_commande(monkeypatch):
    run, state = direct(monkeypatch, "Allume la lampe du garage", [cible("lamp_garage", "turn_on")])
    assert run.requests == [] and state["reponse"]["statut"] == "incompris"


def test_plusieurs_cibles_un_seul_lot(monkeypatch):
    run, state = direct(monkeypatch, "Mets la lumière de la chambre à 30 % et allume la prise du café",
                        [cible("lamp_chambre", "set_brightness", 30, "%"), cible("prise_cafe", "turn_on")])
    assert state["appels_llm"] == 1
    assert [(r.command["action"], r.command["params"]) for r in run.requests] == [
        ("set_brightness", {"brightness": 76}), ("turn_on", {})]
    assert [a["resultat"] for a in state["reponse"]["appareils"]] == ["executee", "executee"]


def test_une_cible_hors_bornes_bloque_tout_le_lot(monkeypatch):
    run, state = direct(monkeypatch, "Mets la lumière de la chambre à 130 % et allume la prise du café",
                        [cible("lamp_chambre", "set_brightness", 130, "%"), cible("prise_cafe", "turn_on")])
    assert run.requests == [] and state["reponse"]["statut"] == "question"


def test_intention_lire_est_repondue_par_le_code_sans_commande(monkeypatch):
    run, state = lancer(monkeypatch, plan("lire", [cible("lamp_chambre", "lire_etat")]), maison=maison_banc,
                        demande="La lampe de la chambre est allumée ?", reponses=[PIEGE])
    assert state["appels_llm"] == 1 and run.requests == []
    assert "éteinte" in state["reponse"]["message"]


def test_plan_inactif_le_modele_ecrit_toujours_la_commande():
    run = Run([appel("commander", {"explication": "x", "commandes": [
        {"device_id": "lamp_1", "action": "turn_on", "params": {}, "delay_ms": 0}]}), AIMessage(content="Fait.")],
        plan_actif=False)
    state = run.ask("Allume lamp_1")
    assert state["appels_llm"] == 3 and len(run.requests) == 1


MODE = [{"action": "set_mode", "label": "set_mode", "params": {
    "type": "object", "additionalProperties": False, "required": ["mode"],
    "properties": {"mode": {"type": "string", "enum": ["heat", "cool"]}}}}]


def contexte_texte():
    from app.schemas.simulation import SimulationContext
    from test_agent_react import POWER, device
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "salon", "name": "Salon"}]},
        "devices": [device("thermo", "thermostat", "salon", "climate", MODE, {"mode": "heat"}),
                    device("lamp_1", "on_off_light", "salon", "switch", POWER, {"state": "OFF"})]})


def test_reglage_texte_garde_le_chemin_du_modele_sans_question():
    from app.agent.commande import MODELE, construire_lot
    lot = construire_lot(plan("commander", [cible("thermo", "set_mode", "cool")]), contexte_texte(), {})
    assert lot.statut == MODELE and lot.question is None
    lot = construire_lot(plan("commander", [cible("thermo", "set_mode")]), contexte_texte(), {})
    assert lot.statut == MODELE


def test_valeur_sans_parametre_est_une_question_du_code():
    from app.agent.commande import QUESTION, construire_lot
    lot = construire_lot(plan("commander", [cible("lamp_1", "turn_on", 50, "%")]), contexte_texte(), {})
    assert lot.statut == QUESTION and lot.question


def test_demande_mixte_la_lecture_nommee_n_est_pas_perdue(monkeypatch):
    from test_agent_react import tool_messages
    run, state = lancer(
        monkeypatch, plan("commander", [cible("lamp_chambre", "turn_on")]), maison=maison_banc,
        demande="Allume la lampe de la chambre et dis-moi la température du salon",
        reponses=[appel("commander", {"explication": "x", "commandes": [
            {"device_id": "lamp_chambre", "action": "turn_on", "params": {}, "delay_ms": 0}]}),
            appel("lire_etat_appareil", {"device_id": "thermostat_salon"}, "c2"), AIMessage(content="Fait.")])
    assert not state["direct"]
    assert any("thermostat_salon" in m.content for m in tool_messages(state))


def test_refus_du_guard_dans_un_lot_direct_dit_fait_refuse_et_non_tente(monkeypatch):
    from test_agent_react import home
    run, state = lancer(
        monkeypatch, plan("commander", [cible("front_door", "unlock"), cible("lamp_1", "turn_on"),
                                        cible("front_door", "unlock")]),
        maison=home, demande="Déverrouille front_door, allume lamp_1 puis déverrouille front_door")
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert state["direct"] and run.sent == ["zigbee2mqtt/sim_maison_lamp_1/set"]
    assert [(a.device_id, a.resultat) for a in reponse.appareils] == [
        ("front_door", "refusee"), ("lamp_1", "executee"), ("front_door", "non_tentee")]
    assert reponse.statut == "refuse"
    for mot in ("Fait", "Refusé", "Non tentée", "Porte"):
        assert mot in reponse.message


def test_demande_ambigue_jamais_deja_fait_meme_si_le_plan_vise_un_appareil_deja_allume(monkeypatch):
    run, state = direct(monkeypatch, "Allume la lumière", [cible("lamp_2", "turn_on")])
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert run.requests == [] and reponse.statut == "question" and "déjà" not in reponse.message
    assert "Lampe de la chambre" in reponse.question


def test_ouvre_sans_appareil_nomme_jamais_deja_fait(monkeypatch):
    run, state = direct(monkeypatch, "Ouvre", [cible("lamp_cuisine", "turn_on")])
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert run.requests == [] and reponse.statut == "incompris" and "déjà" not in reponse.message


def test_deja_fait_seulement_quand_l_appareil_nomme_a_deja_l_etat(monkeypatch):
    run, state = direct(monkeypatch, "Allume lamp_2", [cible("lamp_2", "turn_on")])
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert run.requests == [] and reponse.statut == "deja_fait" and reponse.appareils[0].resultat == "lu"
