"""Transforme les fiches d'appareils en règles du guard : allow, ou deny explicite."""

from jabfy_guard import Policy

from app.devices.fiche import Fiche
from app.schemas.simulation import SimulationContext

ROLE = "core"
MAX_PER_MINUTE = 60


def regles_des_fiches(fiches: list[Fiche], context: SimulationContext) -> list[Policy]:
    """Un deny explicite l'emporte sur l'allow de bus.json : toute action « jamais » ou absente de la fiche
    est refusée. « confirmer » est un allow qui exige une confirmation liée à la commande."""
    annonces = {d.id: [a.action for a in d.actions] for d in context.devices if d.bus is not None}
    regles = []
    for fiche in fiches:
        if fiche.id not in annonces:
            continue
        for action in annonces[fiche.id]:
            droit = fiche.actions.get(action)
            mode = droit.rights.mode if droit is not None else None
            autonome = mode in ("autonome", "confirmer")
            regles.append(Policy(
                id=f"fiche_{fiche.id}_{action}_{'allow' if autonome else 'deny'}",
                effect="allow" if autonome else "deny", home_id=context.home.id,
                roles=[ROLE], devices=[fiche.id], actions=[action],
                **({"max_per_minute": MAX_PER_MINUTE} if autonome else {}),
                **({"require_confirmation": True} if mode == "confirmer" else {}),
            ))
    return regles
