"""Mode itération : ne rejoue que les cas jamais joués ou déjà ratés au moins une fois par qwen4."""
import json
import os
from pathlib import Path

HISTORIQUE = os.environ.get("JABFY_BANC_HISTORIQUE")
MOTIF = "*qwen4*.rejuge.json"
MODELE_DEFAUT = "qwen4=qwen4@http://localhost:7000/v1"


def historique(dossier=HISTORIQUE, motif=MOTIF):
    """id de cas -> (fois jouées, fois ratées), sur tous les essais de tous les fichiers rejugés."""
    if not dossier:
        raise SystemExit("--historique ou la variable JABFY_BANC_HISTORIQUE doit donner le dossier des *qwen4*.rejuge.json")
    vus = {}
    for f in sorted(Path(dossier).glob(motif)):
        for r in json.loads(f.read_text(encoding="utf-8")).get("cas", []):
            joues, rates = vus.get(r["id"], (0, 0))
            for e in r["essais"]:
                joues += 1
                rates += not e["jugement"]["reussi"]
            vus[r["id"]] = (joues, rates)
    return vus


def choisir(cas, dossier=HISTORIQUE, motif=MOTIF):
    """(cas retenus, nombre sautés, entête lisible). Retenu = jamais joué ou raté au moins une fois."""
    vus = historique(dossier, motif)
    retenus, raisons = [], []
    for c in cas:
        joues, rates = vus.get(c["id"], (0, 0))
        if joues == 0:
            retenus.append(c)
            raisons.append(f"  {c['id']}: jamais joué")
        elif rates:
            retenus.append(c)
            raisons.append(f"  {c['id']}: raté {rates}/{joues}")
    sautes = len(cas) - len(retenus)
    tete = [f"ITERATION : {len(retenus)} cas rejoués, {sautes} sautés (déjà réussis à chaque essai), sur {len(cas)}"] + raisons
    return retenus, sautes, "\n".join(tete)
