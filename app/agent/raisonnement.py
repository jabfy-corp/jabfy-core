"""Pensée du modèle : llama.cpp l'envoie dans `reasoning_content`, que langchain_openai ignore.
Le modèle la rend à l'écouteur du run en cours (celui de l'orchestrateur), au fil du flux."""
from contextvars import ContextVar, Token
from typing import Callable

from langchain_openai import ChatOpenAI

NIVEAUX = {
    "aucune": {"reasoning_effort": "none"},
    "faible": {"thinking_budget_tokens": 64},
    "moyenne": {"thinking_budget_tokens": 256},
    "elevee": {},
}

_ecouteur: ContextVar[Callable[[str], None] | None] = ContextVar("pensee_ecouteur", default=None)


def ecouter(fonction: Callable[[str], None]) -> Token:
    return _ecouteur.set(fonction)


def arreter(jeton: Token) -> None:
    _ecouteur.reset(jeton)


def signaler(texte: str) -> None:
    ecouteur = _ecouteur.get()
    if ecouteur is not None and texte:
        ecouteur(texte)


class ModeleRaisonnant(ChatOpenAI):
    def _convert_chunk_to_generation_chunk(self, chunk, default_chunk_class, base_generation_info):
        for choix in chunk.get("choices") or chunk.get("chunk", {}).get("choices") or []:
            delta = choix.get("delta") or {}
            signaler(delta.get("reasoning_content") or "")
        return super()._convert_chunk_to_generation_chunk(chunk, default_chunk_class, base_generation_info)
