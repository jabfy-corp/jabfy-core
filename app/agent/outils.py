"""Tool schemas the model can call (lire_maison, agir); no bus access here."""
# Sample from the LangGraph quickstart: https://docs.langchain.com/oss/python/langgraph/quickstart#1-define-tools-and-model
# (langchain.tools -> langchain_core.tools; init_chat_model(claude) -> ChatOpenAI, built in a function:
# ChatOpenAI needs an API key at construction, so nothing is instantiated at import time)
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

def creer_modele():
    return ChatOpenAI(
        model="gpt-4o",
        temperature=0
    )

# Define tools
@tool
def multiply(a: int, b: int) -> int:
    """Multiply `a` and `b`.

    Args:
        a: First int
        b: Second int
    """
    return a * b

@tool
def add(a: int, b: int) -> int:
    """Adds `a` and `b`.

    Args:
        a: First int
        b: Second int
    """
    return a + b

@tool
def divide(a: int, b: int) -> float:
    """Divide `a` and `b`.

    Args:
        a: First int
        b: Second int
    """
    return a / b

# Augment the LLM with tools
tools = [add, multiply, divide]
tools_by_name = {tool.name: tool for tool in tools}

def creer_modele_avec_outils():
    return creer_modele().bind_tools(tools)
