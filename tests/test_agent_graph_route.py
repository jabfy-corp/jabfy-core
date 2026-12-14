"""GET /agent/graph : la structure réelle du graphe de l'agent, lue dans LangGraph, guard déplié."""

from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

GUARD = {"prendre_commande_suivante", "verifier_schema_et_capacites", "attendre_delai",
         "publier_et_lire_verdict", "renvoyer_verdicts"}


@pytest.fixture
def api():
    with patch("app.main.build_llm_client", return_value=Mock()):
        app = create_app()
    with TestClient(app) as client:
        yield client


def test_graph_route_lists_the_agent_nodes_and_the_unfolded_guard(api):
    data = api.get("/agent/graph").json()
    ids = {n["id"] for n in data["nodes"]}
    assert {"contexte", "reflechir", "trouver", "agir", "maison", "repondre"} <= ids
    assert {f"guard:{name}" for name in GUARD} <= ids
    assert {n["groupe"] for n in data["nodes"] if n["id"].startswith("guard:")} == {"guard"}


def test_graph_route_edges_include_the_real_loops(api):
    edges = {(e["source"], e["target"]) for e in api.get("/agent/graph").json()["edges"]}
    assert ("contexte", "confirmation") in edges
    assert ("confirmation", "reflechir") in edges
    assert ("maison", "agir") in edges
    assert ("guard:publier_et_lire_verdict", "guard:prendre_commande_suivante") in edges
    assert ("guard:renvoyer_verdicts", "agir") in edges
    assert all(set(e) == {"source", "target", "conditional"} for e in api.get("/agent/graph").json()["edges"])
