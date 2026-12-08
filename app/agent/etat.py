"""Agent state shared by graph nodes."""
# Sample from the LangGraph quickstart: https://docs.langchain.com/oss/python/langgraph/quickstart#2-define-state
# (import path langchain.messages -> langchain_core.messages: the `langchain` package is not installed)
from langchain_core.messages import AnyMessage
from typing_extensions import TypedDict, Annotated
import operator

class MessagesState(TypedDict):
    messages: Annotated[list[AnyMessage], operator.add]
    llm_calls: int
