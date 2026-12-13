import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parent))
import test_agent_react  # noqa: E402
from test_agent_conversion import maison_dimmer  # noqa: E402
from test_agent_react import POWER, Run, SimulationContext, appel, commander, device  # noqa: E402

from app.agent.reponse import ReponseAgent, SortieModele, unite_de  # noqa: E402


class ModeleStructure(test_agent_react.ScriptedModel):
    sortie: object = None

    def with_structured_output(self, schema, **kwargs):
        sortie = self.sortie

        def produire(_):
            if isinstance(sortie, Exception):
                raise sortie
            return sortie
        return RunnableLambda(produire)


def maison_thermostat():
    return SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "r1", "status": "running",
        "home": {"id": "maison", "name": "Maison", "rooms": [{"id": "salon", "name": "Salon"}]},
        "devices": [device("thermo", "thermostat", "salon", "climate", [],
                           {"local_temperature": 21.5, "occupied_heating_setpoint": 20, "humidity": 45})],
    })


def lancer(monkeypatch, maison, reponses, modele=test_agent_react.ScriptedModel, sortie=None):
    monkeypatch.setattr(test_agent_react, "home", maison)
    if sortie is not None:
        monkeypatch.setattr(test_agent_react, "ScriptedModel",
                            lambda **kw: ModeleStructure(sortie=sortie, **kw))
    run = Run(reponses)
    return run, run.ask()


def luminosite(pct):
    return appel("commander", {"explication": "x", "commandes": [
        {"device_id": "lamp_chambre", "action": "set_brightness", "params": {"brightness_pct": pct},
         "delay_ms": 0}]})


def test_unites_connues():
    assert unite_de("temperature") == "°C" and unite_de("local_temperature") == "°C"
    assert unite_de("humidity") == "%" and unite_de("brightness") == "%"
    assert unite_de("state") is None


def test_schema_refuse_champ_inconnu_et_statut_hors_liste():
    base = {"statut": "fait", "message": "ok", "appareils": [], "question": None}
    ReponseAgent.model_validate(base)
    with pytest.raises(ValidationError):
        ReponseAgent.model_validate({**base, "extra": 1})
    with pytest.raises(ValidationError):
        ReponseAgent.model_validate({**base, "statut": "inconnu"})


def test_reponse_suit_le_schema_et_garde_un_texte_lisible(monkeypatch):
    run, state = lancer(monkeypatch, maison_dimmer, [luminosite(50), AIMessage(content="C'est fait.")])
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "fait"
    assert state["messages"][-1].content == reponse.message


def test_luminosite_donnee_en_pourcentage_depuis_le_code(monkeypatch):
    run, state = lancer(monkeypatch, maison_dimmer, [luminosite(50), AIMessage(content="C'est fait.")])
    reponse = ReponseAgent.model_validate(state["reponse"])
    [lampe] = reponse.appareils
    assert (lampe.device_id, lampe.valeur, lampe.unite, lampe.resultat) == ("lamp_chambre", 50, "%", "executee")
    assert "50 %" in reponse.message and "127" not in reponse.message


def test_lecture_temperature_avec_unites(monkeypatch):
    run, state = lancer(monkeypatch, maison_thermostat,
                        [appel("lire_etat_appareil", {"device_id": "thermo"}), AIMessage(content="Il fait bon.")])
    reponse = ReponseAgent.model_validate(state["reponse"])
    valeurs = {(a.grandeur, a.valeur, a.unite) for a in reponse.appareils}
    assert ("température", 21.5, "°C") in valeurs and ("humidité", 45, "%") in valeurs
    assert "21.5 °C" in reponse.message and "45 %" in reponse.message
    assert reponse.statut == "info"


def test_message_du_modele_conforme_est_utilise(monkeypatch):
    sortie = SortieModele(message="La lampe est réglée à 50 %.", question=None)
    run, state = lancer(monkeypatch, maison_dimmer, [luminosite(50), AIMessage(content="brouillon")], sortie=sortie)
    assert state["reponse"]["message"] == "La lampe est réglée à 50 %."
    assert state["messages"][-1].content == "La lampe est réglée à 50 %."


def test_valeur_oubliee_par_le_modele_ajoutee_par_le_code(monkeypatch):
    sortie = SortieModele(message="C'est fait.", question=None)
    run, state = lancer(monkeypatch, maison_dimmer, [luminosite(50), AIMessage(content="brouillon")], sortie=sortie)
    assert state["reponse"]["message"].startswith("C'est fait.")
    assert "50 %" in state["reponse"]["message"]


def test_precision_demandee_figure_dans_la_reponse(monkeypatch):
    sortie = SortieModele(message="Je ne sais pas laquelle.", question="Quelle lampe ?")
    run, state = lancer(monkeypatch, maison_dimmer, [AIMessage(content="brouillon")], sortie=sortie)
    assert state["reponse"]["question"] == "Quelle lampe ?"
    assert "Quelle lampe ?" in state["messages"][-1].content


@pytest.mark.parametrize("sortie", [ValueError("json invalide"), None, SortieModele(message="  ", question=None)])
def test_sortie_non_conforme_retombe_sur_le_brouillon(monkeypatch, sortie):
    modele = ModeleStructure
    monkeypatch.setattr(test_agent_react, "home", maison_dimmer)
    monkeypatch.setattr(test_agent_react, "ScriptedModel", lambda **kw: modele(sortie=sortie, **kw))
    state = Run([luminosite(50), AIMessage(content="Réglé.")]).ask()
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.message.startswith("Réglé.") and "50 %" in reponse.message
    assert reponse.statut == "fait"


def test_arret_budget_reste_conforme(monkeypatch):
    run = Run([appel("lister_pieces_et_appareils", {}, f"c{i}") for i in range(10)], budget=3)
    state = run.ask()
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.statut == "incompris" and "Je m'arrête" in reponse.message
    assert state["messages"][-1].content == reponse.message


def test_commande_refusee_est_rapportee(monkeypatch):
    run = Run([commander(("front_door", "unlock")), AIMessage(content="La porte reste fermée.")])
    state = run.ask()
    reponse = ReponseAgent.model_validate(state["reponse"])
    assert reponse.appareils[0].resultat == "refusee"
    assert reponse.statut == "refuse" and reponse.message == "La porte reste fermée."
