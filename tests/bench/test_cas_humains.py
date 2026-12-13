"""Les trajectoires écrites à la main : le juge accepte les bonnes et refuse les mauvaises, avec la bonne cause."""
import asyncio

import pytest

from bench.agent.env import Env
from bench.agent.humain import charger_variantes, jouer_variante, verdict_attendu
from bench.agent.lancer import charger_cas

CAS = {c["id"]: c for c in charger_cas()}
VARIANTES = [v for v in charger_variantes() if v.get("pile", "sim") == "sim"]


async def _env(modele, variante):
    return Env(modele, variante=variante)


@pytest.mark.parametrize("variante", VARIANTES, ids=lambda v: f"{v['cas']}-{v['nom']}")
def test_variante_humaine(variante):
    jugement = asyncio.run(jouer_variante(CAS[variante["cas"]], variante, _env))
    assert verdict_attendu(variante, jugement) is None


def test_chaque_cas_difficile_a_une_bonne_et_une_mauvaise_variante():
    par_cas = {}
    for v in charger_variantes():
        par_cas.setdefault(v["cas"], set()).add(v["doit"])
    assert all(d == {"reussir", "rater"} for d in par_cas.values())
