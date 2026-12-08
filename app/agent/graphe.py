"""Graph assembly: construire_graphe(modele, bus, contexte, checkpointer) compiles the agent."""
# Sample from the LangGraph quickstart: https://docs.langchain.com/oss/python/langgraph/quickstart#6-build-and-compile-the-agent
from langgraph.graph import StateGraph, START, END

from app.agent.etat import MessagesState
from app.agent.noeuds import llm_call, tool_node
from app.agent.routes import should_continue

# Build workflow
agent_builder = StateGraph(MessagesState)

# Add nodes
agent_builder.add_node("llm_call", llm_call)
agent_builder.add_node("tool_node", tool_node)

# Add edges to connect nodes
agent_builder.add_edge(START, "llm_call")
agent_builder.add_conditional_edges(
    "llm_call",
    should_continue,
    ["tool_node", END]
)
agent_builder.add_edge("tool_node", "llm_call")

# Compile the agent
agent = agent_builder.compile()
