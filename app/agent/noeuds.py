"""Nodes of the ReAct loop: contexte, reflechir, trouver, agir, repondre. None of them touches the bus
except reflechir, which publishes the reasoning event; commands only go out through the guard subgraph."""
import json
import re
import time

import openai
from jabfy_bus.core.message import Entity, Value, new_message
from jabfy_bus.core.types import MessageType, TrustLevel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.config import get_config
from pydantic import ValidationError

from app.agent.condition import evaluer, lu
from app.agent.commande import COMMANDES, MODELE, QUESTION, a_proposer, construire_lot
from app.agent.conversion import PARAM_APPAREIL, PARAM_POURCENTAGE, convertir_luminosite
from app.agent.etat import MessagesState
from app.agent.inventaire import nom_court
from app.devices.fiche import DOSSIER_FICHES, charger_fiches
from app.agent.guard import INVALIDE, REFUSEE, EXECUTEE, ECHEC, identifiant_run
from app.agent.outils import LotDeCommandes
from app.agent.plan import ACTION_LECTURE, MESSAGE_INTROUVABLE, Proposition, QUESTION_PRECISER, QUESTION_REFORMULER, Cible, Plan, cibles_lecture, etat_atteint, lecture_seule, schema_plan, valider_plan, vers_plan
from app.devices.resume import resume_fiche
from app.agent.prompt import PROMPT_FINAL, PROMPT_PARAMETRES, PROMPT_PLAN, PROMPT_REFLEXION, construire_prompt
from app.agent.morceaux import morceaux, question as morceau_question
from app.agent.trouver import Index, resoudre, sans_appareil, trouver_appareil
from app.agent.reponse import (ReponseAgent, SortieModele, brouillon, completer, construire_appareils, lecture_fidele,
                               phrase_lecture, phrase_lot_interrompu, phrase_type, statut_depuis_code, non_tentees, Appareil, _nom)
from app.agent.reponse import objets_mesures
from app.core.guard import SOURCE
from app.schemas.simulation import ModelProposal
from app.core.sanitize import sanitize_text, sanitize_tree

ERREURS_SCHEMA = (ValueError, NotImplementedError, TypeError, openai.BadRequestError)
ARRET_BUDGET, ARRET_REPETITION, HORS_PLAN = "budget", "repetition", "hors_plan"
A_CONFIRMER_AGENT = "question_devenue_commande"
PAR_AGENT = "agent"
NOM_REFLEXION = "reflexion"


def _depuis_dernier_humain(messages: list) -> list:
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return messages[index + 1:]
    return messages


def _derniere_demande(state: MessagesState) -> str:
    return str(next((m.content for m in reversed(state["messages"]) if isinstance(m, HumanMessage)), ""))


def _signature(appel: dict) -> str:
    return json.dumps([appel["name"], appel["args"]], sort_keys=True, ensure_ascii=False)


def _echelles_luminosite(contexte) -> dict[str, int]:
    return {device.id: action.params["properties"][PARAM_APPAREIL]["maximum"]
            for device in contexte.devices for action in device.actions
            if action.action == "set_brightness"}


def _lot_valide(args: dict, echelles: dict[str, int] | None = None) -> tuple[list[dict], list[dict]]:
    """Return (batch, verdicts): a malformed batch becomes one 'invalide' verdict the model will read."""
    echelles = echelles or {}
    try:
        lot = LotDeCommandes.model_validate(args)
        commandes = [c.model_dump() for c in lot.commandes]
        for commande in commandes:
            if commande["action"] == "set_brightness" and commande["device_id"] in echelles:
                commande["params"] = convertir_luminosite(commande["params"], echelles[commande["device_id"]])
        proposition = ModelProposal.model_validate({"explanation": lot.explication or "lot", "commands": commandes})
    except ValueError as exc:
        if not isinstance(exc, ValidationError):
            return [], [{"device_id": None, "action": None, "params": {}, "delay_ms": 0,
                         "verdict": INVALIDE, "raison": str(exc)}]
        erreur = exc.errors()[0]
        raison = f"Lot mal formé ({'.'.join(str(p) for p in erreur['loc'])}) : {erreur['msg']}."
        return [], [{"device_id": None, "action": None, "params": {}, "delay_ms": 0,
                     "verdict": INVALIDE, "raison": raison}]
    return [c.model_dump() for c in proposition.commands], []


def _note_plan(plan: dict | None) -> str:
    if not plan or not plan.get("cibles"):
        return ""
    visees = "; ".join(" ".join(str(x) for x in (c["device_id"], c["action"], c.get("valeur"), c.get("unite"))
                                if x is not None) for c in plan["cibles"])
    return f"\nPlan validé par le code ({plan['intention']}) : {visees}. Agis sur ces appareils et ces valeurs."


def _hors_plan(args: dict, plan: dict | None) -> bool:
    """True when a command targets a device or an action the validated plan does not name."""
    if not plan or not plan.get("cibles"):
        return False
    visees = {(c["device_id"], c["action"]) for c in plan["cibles"]}
    lot = args.get("commandes")
    return isinstance(lot, list) and any(
        isinstance(c, dict) and (c.get("device_id"), c.get("action")) not in visees for c in lot)


def _entree_agir(prompt: str, messages: list, plan: dict | None = None) -> list:
    """The reflection travels as a system note: a trailing assistant turn makes small models answer empty."""
    reflexion = [m.content for m in messages if getattr(m, "name", None) == NOM_REFLEXION]
    note = f"\n\nTon analyse de la demande : {reflexion[-1]}{_note_plan(plan)}" if reflexion else ""
    return [SystemMessage(content=prompt + note)] + [m for m in messages if getattr(m, "name", None) != NOM_REFLEXION]


async def _sortie_modele(modele, demande: str, brouillon_modele: str, fiches: list,
                         resultats: list[str] = (), constat: str | None = None) -> SortieModele | None:
    """One schema-constrained call; any non-conforming output returns None and the draft is used."""
    faits = json.dumps([f.model_dump(include={"nom", "grandeur", "valeur", "unite", "resultat", "raison"})
                        for f in fiches], ensure_ascii=False)
    entree = [SystemMessage(content=PROMPT_FINAL), HumanMessage(
        content=f"Demande : {demande}\nFaits : {faits}\n"
                + (f"Résultats des outils : {json.dumps(list(resultats), ensure_ascii=False)}\n" if resultats else "")
                + f"Ton brouillon : {brouillon_modele}"
                + (f"\nNote du plan, écrite avant d'agir, à ne redire que si les faits la confirment : {constat}"
                   if constat else ""))]
    try:
        sortie = await modele.with_structured_output(SortieModele).ainvoke(entree)
        sortie = SortieModele.model_validate(sortie) if not isinstance(sortie, SortieModele) else sortie
    except ERREURS_SCHEMA:
        return None
    sortie.message = sanitize_text(sortie.message, multiline=True)
    sortie.question = sanitize_text(sortie.question) if sortie.question else None
    return sortie if sortie.message.strip() else None


OUI = re.compile(r"\s*(oui|ouais|ok|d'accord|vas-y|confirme|c'est bon)[\s.!]*", re.IGNORECASE)
NON = re.compile(r"\s*(non|annule|stop|laisse tomber|ne fais rien)[\s.!]*", re.IGNORECASE)


COULEURS = {(255, 0, 0): "rouge", (0, 255, 0): "vert", (0, 0, 255): "bleu", (255, 255, 0): "jaune",
            (255, 255, 255): "blanc", (255, 165, 0): "orange", (128, 0, 128): "violet", (255, 192, 203): "rose",
            (0, 255, 255): "cyan", (255, 0, 255): "magenta"}


def _valeur_en_clair(params: dict) -> str:
    couleur = params.get("color")
    if isinstance(couleur, dict) and {"r", "g", "b"} <= set(couleur):
        rvb = (couleur["r"], couleur["g"], couleur["b"])
        nom = COULEURS.get(rvb)
        return f"{nom} {rvb}" if nom else str(rvb)
    return ", ".join(f"{cle} {valeur}" for cle, valeur in params.items())


def phrase_confirmation(commande: dict, appareils: dict) -> str:
    """What the guard will let through if the habitant says yes: device, action and parameters of the command itself."""
    appareil = appareils.get(commande["device_id"])
    nom = nom_court(appareil.name) if appareil is not None else commande["device_id"]
    valeur = _valeur_en_clair(commande["params"])
    if commande["action"] == "set_color":
        action = f"Changer la couleur de « {nom} » en {valeur}"
    else:
        action = f"{commande['action']} sur « {nom} »" + (f" ({valeur})" if valeur else "")
    return f"{action} ? Répondez oui ou non."


MAX_PASSES_CONDITION = 4
ATTENTE_RELECTURE_S = 2.0


def creer_noeuds(modele, modele_outils, bus, contexte, budget_appels: int, plan_actif: bool = True,
                 modele_lectures=None, garde=None, contexte_courant=None):
    maison = contexte.model_dump(exclude={"devices": {"__all__": {"bus"}}})
    maison_propre = sanitize_tree(maison)
    fiches_appareils = {fiche.id: fiche for fiche in charger_fiches(getattr(garde, "fiches_dir", DOSSIER_FICHES))}
    resumes = {id_: resume for id_, fiche in fiches_appareils.items() if (resume := resume_fiche(fiche))}
    prompt = construire_prompt(maison_propre, resumes)
    for device in maison_propre["devices"]:
        if device["id"] in fiches_appareils:
            device["alias"] = fiches_appareils[device["id"]].tous_les_alias()
    mesures = objets_mesures(fiches_appareils.values())
    echelles = _echelles_luminosite(contexte)
    appareils = {device.id: device for device in contexte.devices}
    pourcentages: dict[tuple[str, int], float] = {}
    plan_maison = schema_plan([action.action for device in contexte.devices for action in device.actions])

    def contexte_noeud(state: MessagesState) -> dict:
        """Every turn starts clean; only the messages, the question the agent last asked and the devices the
        conversation last settled on carry over."""
        precedents = [c["device_id"] for c in (state.get("plan") or {}).get("cibles") or []]
        return {"appareils_du_fil": precedents or state.get("appareils_du_fil") or [],"maison": maison, "appels_llm": 0, "statut": "", "lot": [], "courante": None,
                "verdicts": [], "plan": None, "deja_fait": False, "direct": False, "etapes": [{"type": "debut"}],
                "refuses": [], "non_tentees": [], "sautees": [], "suite_conditionnee": [], "question_precedente": (state.get("reponse") or {}).get("question")}

    def confirmation(state: MessagesState) -> dict:
        """The turn after a question from the guard: « oui » replays the stored batch with the confirmation,
        « non » drops it, anything else is a new request."""
        attente = state.get("en_attente")
        if not attente:
            return {}
        libre = {"en_attente": None, "question_precedente": None}
        reponse = _derniere_demande(state)
        premiere = attente["commandes"][0]
        conversation = get_config().get("configurable", {}).get("thread_id", "")
        par_agent = attente.get("par") == PAR_AGENT
        if OUI.fullmatch(reponse) and (par_agent or garde is not None
                                       and garde.confirmer(conversation, premiere["device_id"], premiere["action"])):
            args = {"explication": "Lot confirmé par l'habitant.", "commandes": attente["commandes"]}
            message = AIMessage(content="", tool_calls=[{"name": "commander", "id": "commande-directe", "args": args}])
            return {**libre, "messages": [message], "lot": attente["commandes"], "direct": True,
                    "etapes": [{"type": "appel_outil", "outil": "commander", "args": args, "direct": True}]}
        if NON.fullmatch(reponse):
            sortie = ReponseAgent(statut="info", message="D'accord, je n'envoie rien.")
            return {**libre, "statut": "no_action", "reponse": sortie.model_dump(),
                    "messages": [AIMessage(content=sortie.message)]}
        return libre

    def demande_du_tour(state: MessagesState) -> str:
        """The last request; a reply naming no device (« oui ») is read together with the question it answers.
        When the code cannot settle the device from that question (none found, or several), trouver keeps the
        model's plan, checked by valider_plan, instead of asking again."""
        demande = _derniere_demande(state)
        question = state.get("question_precedente")
        return f"{question} {demande}" if question and sans_appareil(demande, maison_propre) else demande

    async def _plan_modele(messages: list) -> Plan | None:
        try:
            sortie = await modele.with_structured_output(plan_maison).ainvoke(
                [SystemMessage(content=prompt + "\n\n" + PROMPT_PLAN)] + messages)
            sortie = sortie if isinstance(sortie, plan_maison) else plan_maison.model_validate(sortie)
        except ERREURS_SCHEMA:
            return None
        plan = vers_plan(sortie)
        return plan.model_copy(update={"constat": sanitize_text(plan.constat) if plan.constat else None})

    async def reflechir(state: MessagesState) -> dict:
        plan = await _plan_modele(state["messages"]) if plan_actif else None
        extra: dict = {}
        if plan is not None:
            texte = plan.demande_comprise
            extra["plan"] = plan.model_dump()
        else:
            reponse = await modele.ainvoke(
                [SystemMessage(content=prompt + "\n\n" + PROMPT_REFLEXION)] + state["messages"]
            )
            texte = reponse.content if isinstance(reponse.content, str) else str(reponse.content)
        explication = sanitize_text(texte, multiline=True) or "Aucune explication."
        run_id = identifiant_run(get_config())
        bus.publish(new_message(
            MessageType.EVENT, adapter=SOURCE, protocol="internal",
            trust_level=TrustLevel.INTERNAL, correlation_id=run_id,
            entity=Entity(id="automation.core_reasoning", domain="automation", name="Jabfy Core reasoning"),
            value=Value(raw=explication, normalized=explication, datatype="str"),
            raw={"kind": "reasoning", "run_id": run_id, "explanation": explication, "commands": 0},
        ))
        return {"messages": [AIMessage(content=explication, name=NOM_REFLEXION)], "appels_llm": state.get("appels_llm", 0) + 1,
                "etapes": [{"type": "reflexion", "texte": explication}], **extra}

    def trouver(state: MessagesState) -> dict:
        brut = state.get("plan")
        if brut is None:
            return {}
        demande, propose = demande_du_tour(state), Plan.model_validate(brut)
        trouve = trouver_appareil(propose, demande, maison_propre, state.get("appareils_du_fil") or [])
        if demande != _derniere_demande(state) and trouve.intention == "preciser":
            trouve = propose
        plan = valider_plan(trouve, contexte)
        if etat_atteint(plan, contexte, echelles) is None:
            lot = construire_lot(plan, contexte, echelles)
            if lot.statut == QUESTION:
                plan = plan.model_copy(update={"intention": "preciser", "cibles": [], "question": lot.question})
        return {"plan": plan.model_dump(), "deja_fait": etat_atteint(plan, contexte, echelles) is not None,
                "etapes": [{"type": "trouver", "intention": plan.intention,
                            "appareils": [c.device_id for c in plan.cibles]}]}

    async def _propositions(plan: Plan, demande: str, cibles: list) -> dict | None:
        """One schema-constrained call: the model proposes the missing values, it never writes the command."""
        fiches = []
        for cible in cibles:
            action = next(a for a in appareils[cible.device_id].actions if a.action == cible.action)
            fiches.append({"device_id": cible.device_id, "action": cible.action, "valeur_demandee": cible.valeur,
                           "unite": cible.unite, "schema_des_parametres": action.params})
        try:
            sortie = await modele.with_structured_output(Proposition).ainvoke(
                [SystemMessage(content=PROMPT_PARAMETRES),
                 HumanMessage(content=f"Demande : {demande}\nCibles : {json.dumps(fiches, ensure_ascii=False)}")])
            sortie = sortie if isinstance(sortie, Proposition) else Proposition.model_validate(sortie)
        except ERREURS_SCHEMA:
            return None
        resultat: dict = {}
        for p in sortie.propositions:
            resultat[(p.device_id, p.action)] = [(x.nom, x.valeur) for x in p.parametres]
        return resultat

    def _question(plan: Plan, question: str, appels: int) -> dict:
        plan = plan.model_copy(update={"intention": "preciser", "cibles": [], "question": question})
        return {"plan": plan.model_dump(), "statut": "question_code", "appels_llm": appels,
                "etapes": [{"type": "question", "texte": question}]}

    noms_inventaire = Index(maison_propre).connus

    def appareils_en_question(state: MessagesState) -> set[str]:
        """Devices named only in pieces of the request that ask a question (« la lampe est allumée ? »)."""
        questions, ordres = set(), set()
        fil = state.get("appareils_du_fil") or []
        for segment, phrase in morceaux(demande_du_tour(state)):
            ids = set(resoudre(segment, maison_propre, fil).ids)
            (questions if morceau_question(segment, phrase, noms_inventaire) else ordres).update(ids)
        return questions - ordres

    def attente_si_question(state: MessagesState, lot: list[dict]) -> dict | None:
        """A command on a device the habitant only asked about waits for his yes; the guard still judges it."""
        visees = appareils_en_question(state)
        if not lot or not any(c["device_id"] in visees for c in lot):
            return None
        ordonne = sorted(lot, key=lambda c: c["device_id"] not in visees)
        return {"statut": A_CONFIRMER_AGENT, "lot": [], "verdicts": [],
                "en_attente": {"commandes": ordonne, "demande": demande_du_tour(state), "par": PAR_AGENT},
                "etapes": [{"type": "question_devenue_commande", "commandes": ordonne}]}

    def _etat_de(device_id: str) -> dict:
        appareil = appareils.get(device_id)
        return dict(getattr(appareil, "state", None) or {})

    def _nom_de(device_id: str) -> str:
        return _nom(appareils[device_id]) if device_id in appareils else device_id

    def _lire_maintenant(device_id: str) -> dict | None:
        if contexte_courant is None:
            return None
        try:
            appareil = next((d for d in contexte_courant().devices if d.id == device_id), None)
        except Exception:
            return None
        return None if appareil is None else dict(getattr(appareil, "state", None) or {})

    def _etat_courant(device_id: str, commande_envoyee: bool = False) -> dict:
        """L'état relu juste avant l'étape conditionnelle, repli sur le début de la demande. Après une commande
        sur cet appareil, la maison met un instant à répondre : on relit jusqu'au changement, au plus ATTENTE_RELECTURE_S."""
        debut = _etat_de(device_id)
        limite = time.monotonic() + (ATTENTE_RELECTURE_S if commande_envoyee else 0)
        while True:
            etat = _lire_maintenant(device_id)
            if etat is None:
                return debut
            if etat != debut or time.monotonic() >= limite:
                return etat
            time.sleep(0.25)

    def _saute(cible, raison: str) -> dict:
        return {"device_id": cible.device_id, "action": cible.action, "raison": raison}

    def _juger(cible, numero: int, total: int, etat: dict, evenements: list[dict]):
        verdict = evaluer(cible.si, etat, _nom_de(cible.si.device_id))
        if verdict.resultat != "question":
            evenements.append({"type": "condition", "numero": numero, "total": total, "device_id": cible.si.device_id,
                               "branche": "prise" if verdict.resultat == "vrai" else "non prise",
                               "lu": lu(cible.si, etat)})
        return verdict

    def _decider_conditions(plan: Plan):
        """Phase 1: the code evaluates on the reading every condition that does not wait for an earlier step of the
        list. Returns the targets to send now, the steps kept for the next pass, the skipped ones and the panel
        events; or a question when a condition cannot be compared."""
        envoyables, suite, sautees, evenements = [], [], [], []
        commandes_avant = {c.device_id for c in plan.cibles if c.si is None and c.action != ACTION_LECTURE}
        total = len(plan.cibles)
        for numero, cible in enumerate(plan.cibles, 1):
            if cible.si is None:
                envoyables.append(cible)
            elif cible.si.comparaison == "fait" or cible.si.device_id in commandes_avant:
                suite.append(cible.model_dump())
            else:
                verdict = _juger(cible, numero, total, _etat_de(cible.si.device_id), evenements)
                if verdict.resultat == "question":
                    return verdict.texte
                if verdict.resultat == "vrai":
                    envoyables.append(cible.model_copy(update={"si": None}))
                else:
                    sautees.append(_saute(cible, verdict.texte))
            if cible.action != ACTION_LECTURE:
                commandes_avant.add(cible.device_id)
        return envoyables, suite, sautees, evenements

    def _suite_apres_verdicts(state: MessagesState, sautees: list[dict], cibles: list):
        """Next pass: the guard has judged the earlier steps and the code rereads the home. A "fait" step goes only
        if the guard executed the step it names; any other condition is judged on the state read now. A step that
        depends on a step sent in this same pass waits for the next one."""
        faits = {e["device_id"] for e in _depuis_dernier_debut(state.get("etapes", []))
                 if e["type"] == "verdict" and e.get("verdict") == EXECUTEE}
        envoyables, retenues, evenements, ici = [], [], [], set()
        passes = sum(1 for m in _depuis_dernier_humain(state["messages"])
                     if isinstance(m, AIMessage) and any(str(a["id"]).startswith("commande-directe")
                                                         for a in m.tool_calls))
        for brut in state["suite_conditionnee"]:
            cible = Cible.model_validate(brut)
            numero = next((i for i, c in enumerate(cibles, 1) if c.model_dump() == brut), 0)
            total = len(cibles)
            if passes >= MAX_PASSES_CONDITION:
                sautees.append(_saute(cible, "trop d'étapes enchaînées"))
            elif cible.si.device_id in ici:
                retenues.append(brut)
            elif cible.si.comparaison == "fait":
                if cible.si.device_id in faits:
                    envoyables.append(cible.model_copy(update={"si": None}))
                    ici.add(cible.device_id)
                else:
                    sautees.append(_saute(cible, f"l'étape sur {_nom_de(cible.si.device_id)} n'a pas abouti"))
            else:
                verdict = _juger(cible, numero, total,
                                  _etat_courant(cible.si.device_id, cible.si.device_id in faits), evenements)
                if verdict.resultat == "vrai":
                    envoyables.append(cible.model_copy(update={"si": None}))
                    ici.add(cible.device_id)
                else:
                    sautees.append(_saute(cible, verdict.texte))
        return envoyables, retenues, sautees, evenements

    async def commande_directe(state: MessagesState) -> dict | None:
        """Commands written by the code from the validated plan, straight to the guard. What the plan leaves
        open (a text or multi-parameter setting) is proposed by the model as data, checked against the device
        schema by the code; otherwise the agent asks the user. The model never gets the commander tool here."""
        if not state.get("plan") or state.get("deja_fait"):
            return None
        plan = Plan.model_validate(state["plan"])
        if plan.intention != "commander":
            return None
        demande = demande_du_tour(state)
        if set(resoudre(str(demande), maison_propre).ids) - {c.device_id for c in plan.cibles}:
            return None
        appels = state.get("appels_llm", 0)
        if not plan.cibles:
            return _question(plan, QUESTION_PRECISER, appels)
        suite, evenements = [], []
        sautees = list(state.get("sautees") or [])
        identifiant = "commande-directe"
        if any(c.si for c in plan.cibles) or state.get("suite_conditionnee"):
            if state.get("suite_conditionnee"):
                passes = sum(1 for m in _depuis_dernier_humain(state["messages"])
                             if isinstance(m, AIMessage) and any(str(a["id"]).startswith("commande-directe")
                                                                 for a in m.tool_calls))
                identifiant = f"commande-directe-{passes + 1}"
                envoyables, suite, sautees, evenements = _suite_apres_verdicts(state, sautees, plan.cibles)
                plan = plan.model_copy(update={"cibles": envoyables})
            else:
                decision = _decider_conditions(plan)
                if isinstance(decision, str):
                    return _question(plan, decision, appels)
                envoyables, suite, sautees, evenements = decision
                plan = plan.model_copy(update={"cibles": envoyables})
            if not any(c.action != ACTION_LECTURE for c in plan.cibles):
                return {"statut": "no_action", "sautees": sautees, "suite_conditionnee": [],
                        "etapes": [*evenements, {"type": "conditions_sautees", "sautees": sautees}]}
        lot = construire_lot(plan, contexte, echelles)
        if lot.statut == MODELE:
            if appels >= budget_appels:
                return {"statut": ARRET_BUDGET}
            propositions = await _propositions(plan, str(demande), a_proposer(plan, contexte, echelles))
            appels += 1
            if propositions is None:
                return _question(plan, QUESTION_PRECISER, appels)
            lot = construire_lot(plan, contexte, echelles, propositions)
            if lot.statut == MODELE:
                return _question(plan, QUESTION_PRECISER, appels)
        if lot.statut == QUESTION:
            return _question(plan, lot.question, appels)
        args = {"explication": "Commandes écrites par le code à partir du plan.",
                "commandes": lot.commandes}
        valides, verdicts = _lot_valide(args, echelles)
        pourcentages.update(lot.pourcentages)
        message = AIMessage(content="", tool_calls=[{"name": "commander", "id": identifiant, "args": args}])
        return {"messages": [message], "lot": valides, "verdicts": verdicts, "courante": None, "direct": True,
                "appels_llm": appels, "sautees": sautees, "suite_conditionnee": suite,
                "etapes": [*evenements, {"type": "appel_outil", "outil": "commander", "args": args, "direct": True}]}

    async def agir(state: MessagesState) -> dict:
        if not state.get("messages") or not isinstance(state["messages"][-1], AIMessage) \
                or not state["messages"][-1].tool_calls:
            directe = await commande_directe(state)
            if directe is not None:
                return attente_si_question(state, directe.get("lot") or []) or directe
        appels = state.get("appels_llm", 0)
        if appels >= budget_appels:
            return {"statut": ARRET_BUDGET}
        decrire = (state.get("plan") or {}).get("intention") == "decrire"
        lie = modele_lectures if decrire and modele_lectures is not None else modele_outils
        reponse = await lie.ainvoke(_entree_agir(prompt, state["messages"], state.get("plan")))
        deja_vus = {_signature(appel) for message in _depuis_dernier_humain(state["messages"])
                    if isinstance(message, AIMessage) for appel in message.tool_calls}
        if any(_signature(appel) in deja_vus for appel in reponse.tool_calls):
            return {"statut": ARRET_REPETITION, "appels_llm": appels + 1}
        sortie: dict = {"appels_llm": appels + 1}
        commandes = [appel for appel in reponse.tool_calls if appel["name"] == "commander"]
        if commandes and (decrire or _hors_plan(commandes[0]["args"], state.get("plan"))):
            return {**sortie, "statut": HORS_PLAN, "etapes": [{"type": "hors_plan", "args": commandes[0]["args"]}]}
        if commandes:
            appel = commandes[0]
            reponse = AIMessage(content=reponse.content, tool_calls=[appel], id=reponse.id)
            lot, verdicts = _lot_valide(appel["args"], echelles)
            attente = attente_si_question(state, lot)
            if attente is not None:
                return {**sortie, **attente}
            for brut, valide in zip(appel["args"].get("commandes", []), lot):
                pct = (brut.get("params") or {}).get(PARAM_POURCENTAGE) if isinstance(brut, dict) else None
                if pct is not None and PARAM_APPAREIL in valide["params"]:
                    pourcentages[(valide["device_id"], valide["params"][PARAM_APPAREIL])] = pct
            sortie.update(lot=lot, verdicts=verdicts, courante=None)
        sortie["messages"] = [reponse]
        sortie["etapes"] = [{"type": "appel_outil", "outil": appel["name"], "args": appel["args"]}
                            for appel in reponse.tool_calls]
        return sortie

    def lire(state: MessagesState) -> dict:
        """The code calls the read tool for every reading target of the plan: the model does not decide."""
        plan = Plan.model_validate(state["plan"])
        ids = list(dict.fromkeys(c.device_id for c in cibles_lecture(plan)))
        appels = [{"name": "lire_etat_appareil", "id": f"lecture-{i}", "args": {"device_id": device_id}}
                  for i, device_id in enumerate(ids)]
        return {"messages": [AIMessage(content="", tool_calls=appels)],
                "etapes": [{"type": "appel_outil", "outil": a["name"], "args": a["args"], "direct": True}
                           for a in appels]}

    async def repondre_plan(state: MessagesState, plan: Plan) -> dict | None:
        """Answers decided by the plan alone: already done, to clarify, not understood, off-topic."""
        if state.get("deja_fait"):
            fiches = etat_atteint(plan, contexte, echelles)
            statut, graphe, message, question = "deja_fait", "completed", phrase_type("deja_fait", fiches), None
        elif lecture_seule(plan):
            demande = demande_du_tour(state)
            fiches = construire_appareils(_depuis_dernier_humain(state["messages"]), [], appareils, pourcentages,
                                          echelles, str(demande), mesures)
            statut, graphe, message, question = "info", "no_action", phrase_lecture(fiches), None
        elif plan.intention == "preciser":
            fiches, graphe, question = [], "no_action", plan.question
            introuvable = question == QUESTION_REFORMULER
            statut = "incompris" if introuvable else "question"
            message = " ".join(p for p in (MESSAGE_INTROUVABLE if introuvable else None, plan.constat) if p) \
                or "J'ai besoin d'une précision."
        elif plan.intention == "hors_maison":
            fiches, graphe, question, statut = [], "no_action", None, "hors_maison"
            modele_sortie = await _sortie_modele(modele, demande_du_tour(state), plan.constat or "", [])
            message = modele_sortie.message if modele_sortie else phrase_type(statut, [])
        else:
            return None
        reponse = ReponseAgent(statut=statut, message=message, appareils=fiches, question=question)
        texte = f"{message} {question}" if question else message
        return {"statut": graphe, "reponse": reponse.model_dump(), "messages": [AIMessage(content=texte)]}

    def _non_tentees_direct(state: MessagesState, debut: list[dict]) -> list:
        sautees = [Appareil(device_id=s["device_id"], nom=_nom_de(s["device_id"]), action=s["action"],
                            resultat="non_tentee", raison=s["raison"]) for s in state.get("sautees") or []]
        if not state.get("direct"):
            return sautees
        commandes = [c for m in _depuis_dernier_humain(state["messages"]) if isinstance(m, AIMessage)
                     for appel in m.tool_calls if appel["id"].startswith("commande-directe")
                     for c in appel["args"]["commandes"]]
        return [*non_tentees(commandes, [e for e in debut if e["type"] == "verdict"], appareils), *sautees]

    async def repondre(state: MessagesState) -> dict:
        sortie = await _repondre(state)
        ignores = (state.get("plan") or {}).get("ignores") or []
        if not ignores or "reponse" not in sortie:
            return sortie
        phrase = "Je n'ai rien fait pour : " + ", ".join(f"« {sanitize_text(i)} »" for i in ignores) + "."
        reponse = {**sortie["reponse"], "message": f"{sortie['reponse']['message']} {phrase}"}
        question = reponse.get("question")
        texte = f"{reponse['message']} {question}" if question else reponse["message"]
        return {**sortie, "reponse": reponse, "messages": [AIMessage(content=texte)]}

    async def _repondre(state: MessagesState) -> dict:
        if state.get("en_attente"):
            question = phrase_confirmation(state["en_attente"]["commandes"][0], appareils)
            message = "Vous m'avez posé une question : je n'ai rien changé." \
                if state["en_attente"].get("par") == PAR_AGENT else "J'ai besoin de votre accord."
            reponse = ReponseAgent(statut="question", message=message, question=question)
            return {"statut": "no_action", "reponse": reponse.model_dump(),
                    "messages": [AIMessage(content=f"{reponse.message} {question}")]}
        if state.get("statut") == HORS_PLAN:
            reponse = ReponseAgent(statut="question", message="J'ai besoin d'une précision.",
                                   question=QUESTION_PRECISER)
            return {"statut": "no_action", "reponse": reponse.model_dump(),
                    "messages": [AIMessage(content=f"{reponse.message} {reponse.question}")]}
        if state.get("plan"):
            direct = await repondre_plan(state, Plan.model_validate(state["plan"]))
            if direct is not None:
                return direct
        verdicts = [etape["verdict"] for etape in _depuis_dernier_debut(state.get("etapes", []))
                    if etape["type"] == "verdict"]
        sortie: dict = {}
        if state.get("statut") in (ARRET_BUDGET, ARRET_REPETITION):
            raison = ("Je m'arrête : budget d'appels au modèle atteint." if state["statut"] == ARRET_BUDGET
                      else "Je m'arrête : j'allais répéter un appel déjà fait.")
            sortie["statut"] = "stopped"
            brouillon_modele, question = raison, None
        else:
            if REFUSEE in verdicts:
                sortie["statut"] = "partial"
            elif EXECUTEE in verdicts:
                sortie["statut"] = "completed" if not {INVALIDE, ECHEC} & set(verdicts) else "partial"
            elif verdicts:
                sortie["statut"] = "failed"
            else:
                sortie["statut"] = "no_action"
            brouillon_modele, question = None, None
        debut = _depuis_dernier_debut(state.get("etapes", []))
        humains = _depuis_dernier_humain(state["messages"])
        demande = demande_du_tour(state)
        fiches = construire_appareils(humains, [e for e in debut if e["type"] == "verdict"], appareils,
                                      pourcentages, echelles, demande, mesures)
        interrompu = _non_tentees_direct(state, debut)
        lues = [f for f in fiches if f.resultat == "lu"]
        plan_brut = state.get("plan")
        constat = (plan_brut or {}).get("constat")
        commande = plan_brut is not None and _commande_dans(Plan.model_validate(plan_brut))
        if brouillon_modele is None and not interrompu:
            brouillon_modele = brouillon(_depuis_dernier_humain(state["messages"]))
            resultats = [m.content for m in humains if isinstance(m, ToolMessage)] \
                if (state.get("plan") or {}).get("intention") == "decrire" else []
            modele_sortie = await _sortie_modele(modele, demande, brouillon_modele, fiches, resultats,
                                                 constat if commande else None)
            if modele_sortie is not None:
                brouillon_modele, question = modele_sortie.message, modele_sortie.question
        fiches = [*fiches, *interrompu]
        statut = statut_depuis_code(sortie["statut"], fiches, question)
        if statut == "hors_maison" and (state.get("plan") or {}).get("intention") == "decrire":
            statut = "info"
        if lues and not interrompu and not lecture_fidele(brouillon_modele, lues):
            brouillon_modele = " ".join(p for p in (phrase_lecture(lues), phrase_type(statut, fiches)) if p)
        message = phrase_lot_interrompu(fiches) if interrompu else completer(
            brouillon_modele.strip() or phrase_type(statut, fiches), fiches, phrase_type(statut, fiches))
        if constat and not commande and constat not in message:
            message = f"{message} {constat}"
        reponse = ReponseAgent(statut=statut, message=message, appareils=fiches, question=question)
        sortie["reponse"] = reponse.model_dump()
        texte = f"{message} {question}" if question else message
        sortie["messages"] = [AIMessage(content=texte)]
        return sortie

    return {"contexte": contexte_noeud, "confirmation": confirmation, "reflechir": reflechir, "trouver": trouver, "lire": lire, "agir": agir, "repondre": repondre}


def _commande_dans(plan: Plan) -> bool:
    """A plan with a command: its constat was written before the guard spoke, so it is never said as is."""
    return plan.intention == "commander" and len(cibles_lecture(plan)) < len(plan.cibles)


def _depuis_dernier_debut(etapes: list[dict]) -> list[dict]:
    for index in range(len(etapes) - 1, -1, -1):
        if etapes[index]["type"] == "debut":
            return etapes[index + 1:]
    return etapes

