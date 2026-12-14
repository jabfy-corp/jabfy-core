"""Agent state shared by graph nodes (parent graph and guard subgraph)."""
import operator
from typing import Annotated, Any

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict


class MessagesState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    maison: dict[str, Any]
    lot: list[dict[str, Any]]
    courante: dict[str, Any] | None
    verdicts: list[dict[str, Any]]
    etapes: Annotated[list[dict[str, Any]], operator.add]
    appels_llm: int
    statut: str
    reponse: dict[str, Any]
    plan: dict[str, Any] | None
    deja_fait: bool
    direct: bool
    refuses: list[str]
    non_tentees: list[dict[str, Any]]
