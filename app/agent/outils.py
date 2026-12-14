"""Tools the model can call. Reads return sanitized inventory data; commander only declares a batch,
the guard subgraph is what publishes it."""
import json
import os
from datetime import datetime
from typing import Any, Callable

from langchain_core.tools import StructuredTool, tool
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field

from app.core.sanitize import sanitize_tree
from app.schemas.simulation import SimulationContext
from app.simulation.client import SimulationUnavailable

MODELE_DEFAUT = "qwen2.5:1.5b"
OLLAMA_URL = "http://127.0.0.1:11434/v1"

REFLEXION = {
    "0": {"reasoning_effort": "none"},
    "faible": {"thinking_budget_tokens": 64},
    "moyen": {"thinking_budget_tokens": 256},
}


def priorite_du_moment(consigne: str, heure: int | None = None) -> str:
    """AgentOS queue priority: "auto" is fond by day (7h-22h) and idle by night, anything else is used as given."""
    if consigne != "auto":
        return consigne
    heure = datetime.now().hour if heure is None else heure
    return "fond" if 7 <= heure < 22 else "idle"


def creer_modele(modele: str = MODELE_DEFAUT, base_url: str = OLLAMA_URL, api_key: str = "ollama",
                 timeout: float | None = None, priorite: str = ""):
    en_tetes = {"X-Task-Priority": priorite_du_moment(priorite)} if priorite else None
    extra = REFLEXION[os.getenv("JABFY_REFLEXION")] if os.getenv("JABFY_REFLEXION") else None
    return ChatOpenAI(model=modele, base_url=base_url, api_key=api_key, temperature=0, timeout=timeout,
                      default_headers=en_tetes, extra_body=extra)


class Commande(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(description="Identifiant exact de l'appareil, tel que dans l'inventaire.")
    action: str = Field(description="Action annoncée par cet appareil (ex. turn_on, turn_off).")
    params: dict[str, Any] = Field(default_factory=dict, description="Paramètres de l'action, {} si aucun.")
    delay_ms: int = Field(0, description="Attente en millisecondes avant cette commande (0 à 10000).")


class LotDeCommandes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    explication: str = Field(description="Une phrase qui explique le lot.")
    commandes: list[Commande] = Field(description="Commandes dans l'ordre d'exécution.")


def _json(data: Any) -> str:
    return json.dumps(sanitize_tree(data), ensure_ascii=False)


def creer_outils(contexte: SimulationContext,
                 contexte_courant: Callable[[], SimulationContext] | None = None) -> tuple[list, StructuredTool]:
    """Return (read tools, commander). The inventory comes from the snapshot taken at run start; state reads
    ask contexte_courant when given, and fall back to the snapshot if the source is unavailable."""
    appareils = {device.id: device for device in contexte.devices}
    pieces = {room.id: room for room in contexte.home.rooms}

    def etats_courants() -> dict[str, Any]:
        if contexte_courant is None:
            return appareils
        try:
            return {device.id: device for device in contexte_courant().devices}
        except SimulationUnavailable:
            return appareils

    def inconnu(device_id: str) -> str:
        return f"Appareil inconnu : {device_id}. Appareils existants : {', '.join(appareils)}."

    @tool
    def lister_pieces_et_appareils() -> str:
        """Liste les pièces de la maison et les appareils de chacune (id, type)."""
        return _json({
            "revision": contexte.revision,
            "pieces": [{"id": room.id, "nom": room.name,
                        "appareils": [{"id": d.id, "type": d.type} for d in contexte.devices
                                      if d.room_id == room.id]} for room in contexte.home.rooms],
        })

    @tool
    def lire_etat_appareil(device_id: str) -> str:
        """Lit l'état courant d'un appareil (allumé, éteint, verrouillé...)."""
        if device_id not in appareils:
            return inconnu(device_id)
        device = etats_courants().get(device_id, appareils[device_id])
        return _json({"id": device.id, "type": device.type, "piece": device.room_id, "etat": device.state})

    @tool
    def lire_etats(device_ids: list[str]) -> str:
        """Lit l'état courant de plusieurs appareils en un seul appel (liste d'ids)."""
        courants = etats_courants()
        lus, inconnus = [], []
        for device_id in device_ids:
            if device_id not in appareils:
                inconnus.append(inconnu(device_id))
            else:
                device = courants.get(device_id, appareils[device_id])
                lus.append({"id": device.id, "type": device.type, "piece": device.room_id, "etat": device.state})
        return _json({"appareils": lus, "inconnus": inconnus})

    @tool
    def lire_capteurs_piece(room_id: str) -> str:
        """Lit les capteurs d'une pièce (mouvement, température...) avec leur état et leurs derniers événements."""
        if room_id not in pieces:
            return f"Pièce inconnue : {room_id}. Pièces existantes : {', '.join(pieces)}."
        courants = etats_courants()
        return _json([{"id": d.id, "type": d.type, "etat": courants.get(d.id, d).state,
                       "evenements": courants.get(d.id, d).sensor_events}
                      for d in contexte.devices if d.room_id == room_id and not d.actions])

    @tool
    def lister_appareils_piece(room_id: str) -> str:
        """Liste les appareils d'une pièce : nom et id seulement, jamais leur état ni leurs événements."""
        if room_id not in pieces:
            return f"Pièce inconnue : {room_id}. Pièces existantes : {', '.join(pieces)}."
        return _json([{"id": d.id, "nom": d.name} for d in contexte.devices if d.room_id == room_id])

    @tool
    def lire_capacites_appareil(device_id: str) -> str:
        """Liste les actions qu'un appareil accepte, avec le schéma de leurs paramètres."""
        device = appareils.get(device_id)
        if device is None:
            return inconnu(device_id)
        return _json({"id": device.id, "actions": [{"action": c.action, "parametres": c.params}
                                                   for c in device.actions]})

    def commander(explication: str, commandes: list[Commande]) -> str:
        raise RuntimeError("commander is executed by the guard subgraph, never by a tool node")

    outil_commander = StructuredTool.from_function(
        func=commander, name="commander", args_schema=LotDeCommandes,
        description=("Exécute un lot ordonné de commandes sur les appareils. Seul outil qui agit. "
                     "Chaque commande passe une vérification de sécurité qui peut la refuser : "
                     "le résultat te dit ce qui a été exécuté ou refusé, avec la raison."),
    )
    return [lister_pieces_et_appareils, lire_etat_appareil, lire_capteurs_piece,
            lister_appareils_piece, lire_etats, lire_capacites_appareil], outil_commander
