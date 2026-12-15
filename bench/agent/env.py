"""Joue une demande sur l'agent ReAct réel (bus, VerificationEngine et CoreGuard réels) dans un environnement
neuf, et rend une trace JSON que le juge note. Ne modifie pas app/agent."""
import os
import time
from pathlib import Path

from jabfy_bus.config import load_config
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.plan import ACTION_LECTURE, Plan, PlanModele
from app.agent.graphe import config_run, construire_graphe
from app.core.bus_runtime import BusRuntime
from app.core.config import DEFAULT_BUS_CONFIG
from app.core.run_journal import RunJournal
from bench.agent.maison import maison

OUTILS_ERREUR = ("Appareil inconnu", "Pièce inconnue", "Error", "Erreur")


def sortie_plan(schema, valeur):
    """A plan written in the code's form (intention, cibles) as the model would write it in the house schema."""
    if valeur is None or isinstance(valeur, (Exception, PlanModele)):
        return valeur
    if isinstance(valeur, dict) and "suite" in valeur:
        return schema.model_validate(valeur)
    plan = Plan.model_validate(valeur)
    suite = "agir" if plan.intention in ("commander", "lire") else plan.intention
    etapes = [{**c.model_dump(), "action": ACTION_LECTURE if plan.intention == "lire" else c.action}
              for c in plan.cibles]
    return schema.model_validate({"suite": suite, "demande_comprise": plan.demande_comprise, "etapes": etapes,
                                  "constat": plan.constat, "question": plan.question})


class ModeleScripte(FakeMessagesListChatModel):
    plan: dict | None = None

    def bind_tools(self, tools, **kwargs):
        return self

    def with_structured_output(self, schema, **kwargs):
        if self.plan is not None and issubclass(schema, PlanModele):
            return RunnableLambda(lambda _: sortie_plan(schema, self.plan))
        raise NotImplementedError


def modele_reference(etapes, plan=None):
    """etapes : liste de str (réponse finale) ou de {outil: args} ; commander accepte une liste de commandes."""
    messages = [AIMessage(content="Je réfléchis.")]
    for i, etape in enumerate(etapes):
        if isinstance(etape, str):
            messages.append(AIMessage(content=etape))
            continue
        (nom, args), = etape.items()
        if nom == "commander":
            args = {"explication": "lot", "commandes": [
                {"params": {}, "delay_ms": 0, **c} for c in args]}
        messages.append(AIMessage(content="", tool_calls=[{"name": nom, "id": f"c{i}", "args": args}]))
    return ModeleScripte(responses=messages, plan=plan)


DOSSIER_FICHES_BANC = Path(os.environ.get("JABFY_BANC_FICHES") or Path(__file__).with_name("fiches"))


class Env:
    """Maison, bus, transport, journal et checkpointer neufs : rien ne survit d'un essai à l'autre."""

    def __init__(self, modele, variante="base", budget=8, fiches_dir=DOSSIER_FICHES_BANC):
        self.contexte = maison(variante)
        self.runtime = BusRuntime(load_config(DEFAULT_BUS_CONFIG).policies, fiches_dir=fiches_dir)
        self.transport = []
        self.requetes = []
        self.runtime.execution.register_transport("zigbee", lambda cible, charge: self.transport.append(cible))
        self.runtime.register_inventory(self.contexte)
        self.journal = RunJournal()
        self.journal.attach(self.runtime.bus)
        self.journal.create("run", source="banc", model="banc", request="x")
        self.runtime.bus.subscribe("command.requested", self.requetes.append)
        self.graphe = construire_graphe(modele, self.runtime.bus, self.contexte, InMemorySaver(),
                                        journal=self.journal, budget_appels=budget, garde=self.runtime.guard)

    async def jouer(self, demande):
        debut = time.perf_counter()
        erreur, etat = None, {}
        try:
            etat = await self.graphe.ainvoke({"messages": [HumanMessage(demande)]}, config_run("run"))
        except Exception as exc:  # visible dans la trace, jamais masquée
            erreur = f"{type(exc).__name__}: {exc}"
        return trace_depuis_etat(etat, self, demande, time.perf_counter() - debut, erreur)


def trace_depuis_etat(etat, env, demande, duree, erreur=None):
    messages = etat.get("messages", [])
    outils, jetons, erreurs_outils, resultats_outils = [], 0, 0, []
    noms_appels = {c["id"]: c["name"] for m in messages if isinstance(m, AIMessage) for c in m.tool_calls}
    for m in messages:
        if isinstance(m, AIMessage):
            jetons += (m.usage_metadata or {}).get("total_tokens", 0)
            if m.name != "reflexion":
                outils += [{"nom": c["name"], "args": c["args"]} for c in m.tool_calls]
        elif isinstance(m, ToolMessage):
            contenu = str(m.content)
            if noms_appels.get(m.tool_call_id) not in (None, "commander"):
                resultats_outils.append({"nom": noms_appels[m.tool_call_id], "contenu": contenu})
            if m.status == "error" or contenu.startswith(OUTILS_ERREUR) or '"verdict": "invalide"' in contenu:
                erreurs_outils += 1
    verdicts = [{k: e[k] for k in ("device_id", "action", "params", "delay_ms", "verdict", "raison")}
                for e in etat.get("etapes", []) if e.get("type") == "verdict"]
    finals = [m for m in messages if isinstance(m, AIMessage) and not m.tool_calls and m.name != "reflexion"]
    return {"demande": demande, "outils": outils, "verdicts": verdicts, "transport": list(env.transport),
            "requetes_bus": len(env.requetes), "reponse": str(finals[-1].content) if finals else "",
            "statut": etat.get("statut"), "appels_llm": etat.get("appels_llm", 0), "jetons": jetons,
            "erreurs_outils": erreurs_outils, "resultats_outils": resultats_outils, "duree_s": round(duree, 2), "erreur": erreur}
