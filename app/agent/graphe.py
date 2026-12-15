"""Graph assembly: construire_graphe(modele, bus, contexte, checkpointer) compiles the agent.

contexte -> confirmation -> (reflechir | guard | fin) ; reflechir -> trouver -> (lire | agir | repondre); lire (the code calls the read tool) -> lecture -> (agir | repondre); agir -> (maison | guard | repondre); maison returns to agir; guard returns to agir, or goes to repondre
when the code wrote the commands itself (commande.py).
"""
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode

from app.agent.etat import MessagesState
from app.agent.guard import construire_sous_graphe_guard
from app.agent.noeuds import creer_noeuds
from app.agent.outils import creer_outils
from app.devices.fiche import DOSSIER_FICHES, charger_fiches
from app.agent.routes import apres_agir, apres_confirmation, apres_guard, apres_lecture, apres_trouver

BUDGET_APPELS = 8
RECURSION_LIMIT = 40


def config_run(run_id: str, conversation_id: str | None = None) -> dict:
    """One run per message; the conversation is the checkpointer thread, so a follow-up sees the earlier turns."""
    return {"configurable": {"thread_id": conversation_id or run_id, "run_id": run_id},
            "recursion_limit": RECURSION_LIMIT}


def construire_graphe(modele, bus, contexte, checkpointer=None, *, journal=None,
                      budget_appels: int = BUDGET_APPELS, plan_actif: bool = True, contexte_courant=None, garde=None):
    fiches = charger_fiches(getattr(garde, "fiches_dir", DOSSIER_FICHES))
    lectures, commander = creer_outils(contexte, contexte_courant, fiches)
    noeuds = creer_noeuds(modele, modele.bind_tools([*lectures, commander]), bus, contexte, budget_appels,
                           plan_actif, modele.bind_tools(lectures), garde, contexte_courant)

    constructeur = StateGraph(MessagesState)
    constructeur.add_node("contexte", noeuds["contexte"])
    constructeur.add_node("confirmation", noeuds["confirmation"])
    constructeur.add_node("reflechir", noeuds["reflechir"])
    constructeur.add_node("trouver", noeuds["trouver"])
    constructeur.add_node("lire", noeuds["lire"])
    constructeur.add_node("lecture", ToolNode(lectures, handle_tool_errors=True))
    constructeur.add_node("agir", noeuds["agir"])
    constructeur.add_node("maison", ToolNode(lectures, handle_tool_errors=True))
    constructeur.add_node("guard", construire_sous_graphe_guard(bus, contexte, journal))
    constructeur.add_node("repondre", noeuds["repondre"])
    constructeur.add_edge(START, "contexte")
    constructeur.add_edge("contexte", "confirmation")
    constructeur.add_conditional_edges("confirmation", apres_confirmation, ["reflechir", "guard", END])
    constructeur.add_edge("reflechir", "trouver")
    constructeur.add_conditional_edges("trouver", apres_trouver, ["lire", "agir", "repondre"])
    constructeur.add_edge("lire", "lecture")
    constructeur.add_conditional_edges("lecture", apres_lecture, ["agir", "repondre"])
    constructeur.add_conditional_edges("agir", apres_agir, ["maison", "guard", "repondre"])
    constructeur.add_edge("maison", "agir")
    constructeur.add_conditional_edges("guard", apres_guard, ["agir", "repondre"])
    constructeur.add_edge("repondre", END)
    return constructeur.compile(checkpointer=checkpointer)


class _ModeleVide:
    def bind_tools(self, _outils):
        return self


class _BusVide:
    def subscribe(self, *_args, **_kwargs) -> None:
        return None


def structure_graphe() -> dict:
    """Shape of the real compiled graph (guard subgraph unfolded), read from LangGraph itself; no run, no model."""
    from app.schemas.simulation import SimulationContext

    contexte = SimulationContext.model_validate({
        "schema_version": 1, "simulation": True, "revision": "structure", "status": "running",
        "home": {"id": "structure", "name": "structure", "rooms": []}, "devices": []})
    graphe = construire_graphe(_ModeleVide(), _BusVide(), contexte).get_graph(xray=True)
    noeuds = [{"id": n.id, "groupe": n.id.split(":")[0] if ":" in n.id else None}
              for n in graphe.nodes.values()]
    aretes = [{"source": e.source, "target": e.target, "conditional": bool(e.conditional)} for e in graphe.edges]
    return {"nodes": noeuds, "edges": aretes}
