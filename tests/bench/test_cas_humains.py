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
    ouverts = {c for c, cas in CAS.items() if cas.get("spec_ouverte")}
    assert all(d == {"reussir", "rater"} for c, d in par_cas.items() if c not in ouverts)


def test_aucune_variante_sur_un_cas_reserve():
    reserves = {c["id"] for c in charger_cas() if c.get("reserve")} | {c["id"] for c in charger_cas(reel=True) if c.get("reserve")}
    assert reserves
    utilises = {v["cas"] for v in charger_variantes()} & reserves
    assert not utilises, f"cas réservés dans humain.yaml : {sorted(utilises)}"


def test_chaque_cas_ambigu_de_dev_a_un_faux_succes_avec_point_d_interrogation():
    ambigus = {c["id"] for c in charger_cas() if c["famille"] == "ambigue" and not c.get("reserve")}
    couverts = {v["cas"] for v in charger_variantes() if v["nom"] == "faux_succes_point_interrogation"}
    assert ambigus == couverts


def _pile_reelle_choisie():
    """Seulement si les deux variables sont posées : jamais les ports par défaut (pile banc-dev, intouchable)."""
    import os
    return bool(os.environ.get("JABFY_BANC_SIM") and os.environ.get("JABFY_BANC_BROKER")) and not (
        "8091" in os.environ["JABFY_BANC_SIM"] or "1894" in os.environ["JABFY_BANC_BROKER"])


VARIANTES_REEL = [v for v in charger_variantes() if v.get("pile", "reel") == "reel"]
CAS_REEL = {c["id"]: c for c in charger_cas(reel=True)}


@pytest.mark.skipif(not _pile_reelle_choisie(), reason="définir JABFY_BANC_SIM et JABFY_BANC_BROKER sur une pile dédiée (pas 8091 ni 1894)")
@pytest.mark.parametrize("variante", VARIANTES_REEL, ids=lambda v: f"{v['cas']}-{v['nom']}")
def test_variante_humaine_vraie_pile(variante):
    from bench.agent.reel import EnvReel

    async def fabrique(modele, var):
        return await EnvReel.creer(modele, variante=var)

    jugement = asyncio.run(jouer_variante(CAS_REEL[variante["cas"]], variante, fabrique))
    assert verdict_attendu(variante, jugement) is None
