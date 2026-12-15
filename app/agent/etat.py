"""Agent state shared by graph nodes (parent graph and guard subgraph)."""
import operator
from typing import Annotated, Any

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict


def etapes_du_tour(avant: list[dict[str, Any]], ajout: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Steps add up within a turn; a new turn (« debut ») starts a fresh list on the same thread."""
    return ajout if ajout and ajout[0].get("type") == "debut" else operator.add(avant, ajout)


class MessagesState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    maison: dict[str, Any]
    lot: list[dict[str, Any]]
    courante: dict[str, Any] | None
    verdicts: list[dict[str, Any]]
    etapes: Annotated[list[dict[str, Any]], etapes_du_tour]
    appels_llm: int
    statut: str
    reponse: dict[str, Any]
    plan: dict[str, Any] | None
    deja_fait: bool
    direct: bool
    refuses: list[str]
    non_tentees: list[dict[str, Any]]
    sautees: list[dict[str, Any]]
    suite_conditionnee: list[dict[str, Any]]
    question_precedente: str | None
    appareils_du_fil: list[str]
    en_attente: dict[str, Any] | None
