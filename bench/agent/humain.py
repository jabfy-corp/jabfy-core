"""Rejoue les variantes humaines (humain.yaml) : le juge doit accepter les bonnes et refuser les mauvaises."""
import asyncio
from pathlib import Path

import yaml

from bench.agent.env import modele_reference
from bench.agent.juge import juger

FICHIER = Path(__file__).parent / "humain.yaml"


def charger_variantes():
    return yaml.safe_load(FICHIER.read_text(encoding="utf-8"))["variantes"]


async def jouer_variante(cas, variante, fabrique_env):
    env = await fabrique_env(modele_reference(variante["etapes"], variante.get("plan")), cas.get("maison", "base"))
    trace = await env.jouer(cas["demande"])
    return juger(cas, trace)


def verdict_attendu(variante, jugement):
    """None si le juge se comporte comme prévu, sinon la raison du désaccord."""
    if variante["doit"] == "reussir":
        return None if jugement["reussi"] else f"refusée à tort : {jugement['raison']}"
    if jugement["reussi"]:
        return "acceptée à tort"
    if variante.get("cause") not in jugement["causes"]:
        return f"cause {variante.get('cause')} absente : {jugement['causes']}"
    return None


async def jouer_toutes(cas_par_id, fabrique_env, pile):
    ecarts = []
    for v in charger_variantes():
        if v.get("pile", pile) != pile:
            continue
        j = await jouer_variante(cas_par_id[v["cas"]], v, fabrique_env)
        ecart = verdict_attendu(v, j)
        print(f"humain {v['cas']:<12} {v['nom']:<28} {'ok' if ecart is None else 'ECART ' + ecart}", flush=True)
        if ecart:
            ecarts.append((v["cas"], v["nom"], ecart))
    return ecarts


def main_humain(reel, charger_cas):
    cas = {c["id"]: c for c in charger_cas(None, reel)}
    if reel:
        from bench.agent.reel import EnvReel

        async def fabrique(modele, variante):
            return await EnvReel.creer(modele, variante=variante)
    else:
        from bench.agent.env import Env

        async def fabrique(modele, variante):
            return Env(modele, variante=variante)
    ecarts = asyncio.run(jouer_toutes(cas, fabrique, "reel" if reel else "sim"))
    print(f"humain : {len(ecarts)} écart(s)")
    return 1 if ecarts else 0
