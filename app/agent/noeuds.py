"""Graph nodes specific to the ReAct loop: modele, lecture, validation, repondre."""
# Sample from the LangGraph quickstart: https://docs.langchain.com/oss/python/langgraph/quickstart#3-define-model-node
# (model_with_tools is created lazily by outils.creer_modele_avec_outils; the system message text lives in prompt.py)
from langchain_core.messages import SystemMessage, ToolMessage

from app.agent.outils import creer_modele_avec_outils, tools_by_name
from app.agent.prompt import SYSTEM_PROMPT

def llm_call(state: dict):
    """LLM decides whether to call a tool or not"""
    model_with_tools = creer_modele_avec_outils()

    return {
        "messages": [
            model_with_tools.invoke(
                [
                    SystemMessage(
                        content=SYSTEM_PROMPT
                    )
                ]
                + state["messages"]
            )
        ],
        "llm_calls": state.get('llm_calls', 0) + 1
    }

# Sample from the LangGraph quickstart: https://docs.langchain.com/oss/python/langgraph/quickstart#4-define-tool-node
def tool_node(state: dict):
    """Performs the tool call"""

    result = []
    for tool_call in state["messages"][-1].tool_calls:
        tool = tools_by_name[tool_call["name"]]
        observation = tool.invoke(tool_call["args"])
        result.append(ToolMessage(content=observation, tool_call_id=tool_call["id"]))
    return {"messages": result}
