"""Fiche d'appareil proche du W3C Thing Description, avec les droits donnés par l'utilisateur."""

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DOSSIER_FICHES = Path(__file__).resolve().parents[2] / "config" / "devices"


class Droits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["autonome", "confirmer", "jamais"]


class ActionFiche(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = ""
    rights: Droits


class Fiche(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    context: str = Field(alias="@context")
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    type: str = Field(alias="@type", min_length=1)
    actions: dict[str, ActionFiche] = Field(min_length=1)


def charger_fiches(dossier: Path = DOSSIER_FICHES) -> list[Fiche]:
    dossier = Path(dossier)
    if not dossier.is_dir():
        return []
    return [Fiche.model_validate(json.loads(chemin.read_text(encoding="utf-8")))
            for chemin in sorted(dossier.glob("*.json"))]
