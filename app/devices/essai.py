"""Essai réel d'une fiche en brouillon : la commande « allumer » passe par le vrai guard, avec la fiche à essayer."""

import tempfile
from pathlib import Path
from typing import Callable
from uuid import uuid4

from jabfy_bus.config import load_config
from jabfy_bus.core.message import Entity, new_message
from jabfy_bus.core.types import MessageType, TrustLevel

from app.core.bus_runtime import BusRuntime
from app.core.config import DEFAULT_BUS_CONFIG
from app.core.guard import SOURCE
from app.devices.fiche import Fiche
from app.schemas.simulation import SimulationContext

ACTION_ESSAI = "turn_on"


def essayer(fiche: Fiche, contexte: SimulationContext, actives: list[Fiche],
            envoyer: Callable[[str, object], None]) -> str | None:
    """None si le guard a laissé passer et que la commande est partie ; sinon la raison, en français."""
    appareil = next((d for d in contexte.devices if d.id == fiche.id and d.bus is not None), None)
    if appareil is None:
        return "l'appareil n'existe plus dans la maison"
    if ACTION_ESSAI not in fiche.actions:
        return "la fiche ne contient pas l'action « allumer »"
    with tempfile.TemporaryDirectory() as dossier:
        for f in [*actives, fiche]:
            (Path(dossier) / f"{f.id}.json").write_text(
                f.model_dump_json(by_alias=True, exclude_none=True), encoding="utf-8")
        runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies, fiches_dir=dossier)
        runtime.execution.register_transport("zigbee", envoyer)
        runtime.register_inventory(contexte)
        resultats: dict[str, object] = {}
        for sujet in ("command.rejected", "command.executed"):
            runtime.bus.subscribe(sujet, lambda m: resultats.setdefault(m.correlation_id or "", m), name="essai")
        run_id = f"essai-{uuid4()}"
        requete = new_message(
            MessageType.COMMAND_REQUESTED, adapter=SOURCE, protocol="internal", trust_level=TrustLevel.INTERNAL,
            correlation_id=run_id,
            entity=Entity(id=appareil.bus.entity_id, domain=appareil.bus.domain, location=appareil.room_id),
            command={"action": ACTION_ESSAI, "params": {}, "protocol": "zigbee", "target": appareil.bus.topic},
            raw={"run_id": run_id, "device_id": appareil.id, "conversation_id": run_id})
        runtime.bus.publish(requete)
    reponse = resultats.get(requete.message_id)
    if reponse is None:
        return "le guard n'a rendu aucun verdict"
    if reponse.raw.get("success") is True:
        return None
    decision = reponse.raw.get("decision") or {}
    return decision.get("reason") or str(reponse.raw.get("error") or "la commande a échoué")
