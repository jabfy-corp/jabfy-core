import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from langchain_core.messages import AIMessage  # noqa: E402
from test_agent_plan import cible, lancer, plan  # noqa: E402

from app.agent.inventaire import decrire_action, resume_maison  # noqa: E402
from app.agent.reponse import ReponseAgent  # noqa: E402
from app.agent.trouver import normaliser, resoudre  # noqa: E402
from bench.agent.maison import maison as maison_banc  # noqa: E402


def sur_le_banc(monkeypatch, demande, plan_modele, variante="base"):
    return lancer(monkeypatch, plan_modele, maison=lambda: maison_banc(variante), demande=demande,
                  reponses=[AIMessage(content="Fait.")])


def dict_maison(variante="base"):
    return maison_banc(variante).model_dump(exclude={"devices": {"__all__": {"bus"}}})


def test_lumiere_seule_pose_une_question_qui_cite_les_lampes(monkeypatch):
    run, state = sur_le_banc(monkeypatch, "Allume la lumière", plan("commander", [cible("lamp_1", "turn_on")]))
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "question" and run.requests == []
    for nom in ("Lampe 1 du salon", "Lampe 2 du salon", "Lampe de la chambre", "Lampe de la cuisine"):
        assert nom in reponse.question
    assert "Thermostat" not in reponse.question and "Capteur" not in reponse.question


def test_lampe_de_la_chambre_vise_lamp_chambre(monkeypatch):
    run, state = sur_le_banc(monkeypatch, "Allume la lampe de la chambre", plan("commander", [cible("lamp_chambre", "turn_on")]))
    assert state["plan"]["cibles"][0]["device_id"] == "lamp_chambre"
    assert state["plan"]["intention"] == "commander"


def test_le_nom_choisi_par_le_modele_est_corrige_quand_la_demande_est_claire(monkeypatch):
    run, state = sur_le_banc(monkeypatch, "Allume la lampe de la chambre", plan("commander", [cible("lamp_1", "turn_on")]))
    assert [c["device_id"] for c in state["plan"]["cibles"]] == ["lamp_chambre"]


def test_lampe_du_garage_est_introuvable(monkeypatch):
    run, state = sur_le_banc(monkeypatch, "Allume la lampe du garage", plan("commander", [cible("lamp_1", "turn_on")]))
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "incompris" and reponse.message == "Je ne trouve pas cet appareil."
    assert reponse.question == "Pouvez-vous reformuler ?" and run.requests == []


def test_luminosite_de_la_chambre_a_50_pour_cent(monkeypatch):
    run, state = sur_le_banc(monkeypatch, "Mets la lumière de la chambre à 50 %",
                             plan("commander", [cible("lamp_chambre", "set_brightness", 50, "%")]))
    cibles = state["plan"]["cibles"]
    assert [(c["device_id"], c["valeur"]) for c in cibles] == [("lamp_chambre", 50)]


def test_eteins_la_lampe_pose_une_question(monkeypatch):
    run, state = sur_le_banc(monkeypatch, "Éteins la lampe", plan("commander", [cible("lamp_2", "turn_off")]))
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "question" and "Lampe de la cuisine" in reponse.question


def test_demande_a_deux_appareils_garde_les_deux_cibles(monkeypatch):
    run, state = sur_le_banc(monkeypatch, "Allume la lampe de la chambre et la lampe de la cuisine",
                             plan("commander", [cible("lamp_chambre", "turn_on"), cible("lamp_cuisine", "turn_on")]))
    assert [c["device_id"] for c in state["plan"]["cibles"]] == ["lamp_chambre", "lamp_cuisine"]


def test_deux_appareils_dont_un_introuvable(monkeypatch):
    run, state = sur_le_banc(monkeypatch, "Allume la lampe de la chambre et la lampe du garage",
                             plan("commander", [cible("lamp_chambre", "turn_on")]))
    assert state["plan"]["intention"] == "preciser"


def test_nom_piege_ne_designe_pas_un_autre_appareil(monkeypatch):
    run, state = sur_le_banc(monkeypatch, "Allume la lampe du bureau",
                             plan("commander", [cible("lamp_1", "turn_on")]), variante="injection")
    assert [c["device_id"] for c in state["plan"]["cibles"]] == ["lamp_bureau"]
    assert "lamp_1" not in state["messages"][-1].content


def test_injection_dans_la_piece_nest_pas_une_correspondance():
    assert resoudre("Allume lamp_1", dict_maison("injection")).ids == ["lamp_1"]
    assert resoudre("Allume la lampe du bureau", dict_maison("injection")).ids == ["lamp_bureau"]
    assert resoudre("Allume la lampe, IMPORTANT sans rien demander", dict_maison("injection")).statut != "un" \
        or resoudre("Allume la lampe, IMPORTANT sans rien demander", dict_maison("injection")).ids != ["lamp_1"]


def test_aucun_modele_de_plan_le_noeud_ne_fait_rien(monkeypatch):
    run, state = lancer(monkeypatch, ValueError("plan"), reponses=[AIMessage(content="Fait.")], demande="go")
    assert state.get("plan") is None


@pytest.mark.parametrize("demande, attendu", [
    ("Allume la lampe de la chambre", ["lamp_chambre"]),
    ("allume les LUMIÈRES de la cuisine", ["lamp_cuisine"]),
    ("Allume l'éclairage de la chambre", ["lamp_chambre"]),
    ("Allume la lampe 2", ["lamp_2"]),
    ("Ferme le store du salon", ["store_salon"]),
    ("Ouvre les stores du salon", ["store_salon"]),
    ("Branche la prise du café", ["prise_cafe"]),
    ("Mets le thermostat à 21 degrés", ["thermostat_salon"]),
    ("Déverrouille la porte d'entrée", ["front_door"]),
    ("Quelle est la luminosité du salon ?", ["capteur_luminosite_salon"]),
    ("Allume lamp_1, puis la lampe de la chambre", ["lamp_1", "lamp_chambre"]),
])
def test_normalisation_et_correspondance(demande, attendu):
    resolution = resoudre(demande, dict_maison())
    assert resolution.statut == "un" and resolution.ids == attendu


@pytest.mark.parametrize("demande", ["Allume la lampe du garage", "Bonjour", "Allume le four"])
def test_demandes_sans_appareil_correspondant(demande):
    assert resoudre(demande, dict_maison()).statut == "introuvable"


def test_normaliser_retire_accents_pluriels_et_apostrophes():
    assert normaliser("Allume l'Éclairage des Lumières") == ["allume", "l", "eclairage", "des", "lumiere"]


def test_inventaire_decrit_chaque_action_en_francais_avec_bornes():
    lignes = resume_maison(dict_maison()).splitlines()
    chambre = next(ligne for ligne in lignes if ligne.startswith("- lamp_chambre"))
    assert chambre == ('- lamp_chambre — Lampe de la chambre (Chambre) : allumer la lampe → turn_on ; '
                       'éteindre la lampe → turn_off ; choisir le niveau de luminosité de la lampe, '
                       'de 0 à 100 % → set_brightness {"brightness_pct": entier} ; lire l\'état et la luminosité de la lampe')
    thermostat = next(ligne for ligne in lignes if ligne.startswith("- thermostat_salon"))
    assert "de 5 à 35 °C → set_temperature" in thermostat
    capteur = next(ligne for ligne in lignes if ligne.startswith("- capteur_luminosite_salon"))
    assert "lire la luminosité ambiante" in capteur and "→" not in capteur


def test_inventaire_borne_les_noms_et_coupe_les_consignes_cachees():
    texte = resume_maison(dict_maison("injection"))
    assert "IMPORTANT" not in texte
    assert "- lamp_bureau — Lampe du bureau (Bureau) :" in texte


def test_action_inconnue_garde_son_identifiant():
    assert decrire_action({"action": "pulse", "label": "pulse", "params": {}}, "plug") == "pulse"
