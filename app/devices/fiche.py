"""Fiche d'appareil proche du W3C Thing Description, avec les droits donnés par l'utilisateur."""

import json
import unicodedata
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.sanitize import sanitize_text

DESCRIPTION_MAX = 200
USAGE_MAX = 70
DOSSIER_FICHES = Path(__file__).resolve().parents[2] / "config" / "devices"


class Droits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["autonome", "confirmer", "jamais"]


class ActionFiche(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = ""
    rights: Droits


class Propriete(BaseModel):
    """Mesure que l'appareil rapporte, en lecture seule, comme une `property` du Thing Description."""
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    title: str = ""
    type: Literal["number", "integer", "string", "boolean"] = "number"
    unit: str | None = None
    read_only: Literal[True] = Field(True, alias="readOnly")


class ObjetMesure(BaseModel):
    """Ce sur quoi l'appareil est branché : le « feature of interest » que sa mesure décrit."""
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    name: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    kind: str = ""
    must_stay_on: bool = Field(False, alias="mustStayOn")
    since: date | None = None
    possessif: Literal["ton", "ta"] = "ton"


class Essai(BaseModel):
    """L'essai réel qui a précédé l'activation : la commande envoyée par le guard, et ce que l'habitant a vu."""
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    action: str = Field(min_length=1)
    oui: Literal[True]
    fait_le: date = Field(alias="date")


class Fiche(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    context: str = Field(alias="@context")
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    type: str = Field(alias="@type", min_length=1)
    actions: dict[str, ActionFiche] = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    properties: dict[str, Propriete] = Field(default_factory=dict)
    feature_of_interest: ObjetMesure | None = Field(None, alias="featureOfInterest")
    sources: dict[str, Literal["manuel", "appareil", "habitant"]] = Field(default_factory=dict)
    essai: Essai | None = None
    description: str | None = Field(None, max_length=DESCRIPTION_MAX)
    usage: str | None = Field(None, max_length=USAGE_MAX)

    @field_validator("description", "usage")
    @classmethod
    def _texte_propre(cls, texte: str | None) -> str | None:
        if texte is None:
            return None
        texte = texte.strip()
        if sanitize_text(texte, DESCRIPTION_MAX) != texte:
            raise ValueError("le texte ne doit contenir ni retour à la ligne, ni caractère invisible, ni balise")
        return texte

    def tous_les_alias(self) -> list[str]:
        objet = self.feature_of_interest
        return [*self.aliases, *([objet.name, *objet.aliases] if objet else [])]


def charger_fiches(dossier: Path = DOSSIER_FICHES) -> list[Fiche]:
    dossier = Path(dossier)
    if not dossier.is_dir():
        return []
    fiches = [Fiche.model_validate(json.loads(chemin.read_text(encoding="utf-8")))
              for chemin in sorted(dossier.glob("*.json"))]
    _refuser_alias_en_double(fiches)
    return fiches


def _cle_alias(alias: str) -> str:
    sans_accent = "".join(c for c in unicodedata.normalize("NFKD", alias.lower()) if not unicodedata.combining(c))
    return " ".join(sans_accent.split())


def _refuser_alias_en_double(fiches: list[Fiche]) -> None:
    proprietaires: dict[str, str] = {}
    for fiche in fiches:
        for alias in {_cle_alias(a) for a in fiche.tous_les_alias()}:
            if proprietaires.setdefault(alias, fiche.id) != fiche.id:
                raise ValueError(f"Alias « {alias} » en double : fiches {proprietaires[alias]} et {fiche.id}.")
