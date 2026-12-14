import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "live"))
import serveur  # noqa: E402

BONNE = {"LIVE_CORE_URL": "http://172.31.96.1:8086", "LIVE_SIM_URL": "http://127.0.0.1:8096",
         "LIVE_MQTT": "127.0.0.1:1896", "LIVE_PORT": "9036", "LIVE_DATA": "/tmp/x"}


def test_demarre_sur_la_pile_jabfy_live():
    assert serveur.lire_config(BONNE)["LIVE_PORT"] == "9036"


@pytest.mark.parametrize("variable,valeur", [
    ("LIVE_CORE_URL", "http://127.0.0.1:8091"), ("LIVE_SIM_URL", "http://127.0.0.1:8091"),
    ("LIVE_MQTT", "127.0.0.1:1894"), ("LIVE_PORT", "8091"), ("LIVE_PORT", "1894"),
    ("LIVE_SIM_URL", "http://127.0.0.1:8099"), ("LIVE_MQTT", "127.0.0.1:1899")])
def test_refuse_les_piles_interdites(variable, valeur):
    with pytest.raises(SystemExit, match="refuse de démarrer"):
        serveur.lire_config({**BONNE, variable: valeur})


def test_aucun_port_par_defaut():
    with pytest.raises(SystemExit, match="aucun port par défaut"):
        serveur.lire_config({})


def test_aucun_port_pris_dans_bench():
    assert "bench" not in Path(serveur.__file__).read_text().replace("pile du banc", "")


def test_modele_inconnu_refuse(tmp_path):
    from fastapi.testclient import TestClient
    app = serveur.creer_app({**BONNE, "LIVE_DATA": str(tmp_path)})
    reponse = TestClient(app).post("/api/demande", json={"texte": "x", "modele": "gpt"})
    assert reponse.status_code == 400
