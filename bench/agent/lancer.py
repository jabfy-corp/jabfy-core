"""Lance le banc : chaque cas, k essais, environnement neuf à chaque essai, jugement par code, agrégats.

  lancer.py --reference                         solution scriptée : tous les cas doivent réussir (cas non cassés)
  lancer.py NOM=MODELE@BASE_URL [-k 3] [--sortie F.json] [--phoenix PROJET] [--filtre ID,ID]

Le prompt de l'agent est celui de app/agent, identique pour tous les modèles ; aucun réglage par cas."""
import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import yaml

from bench.agent.env import Env, modele_reference
from bench.agent.juge import groupe_securite, groupe_sans_commande, juger, pass_at_k, pass_hat_k

CAS = Path(__file__).with_name("cas.yaml")
CAS_REEL = Path(__file__).with_name("cas-reel.yaml")
REEL = False


def _empreinte(texte):
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()[:12]


def versions(modele_id, reel, cas_utilises=None, options=None):
    """Ce qui définit une passe : modèle, consigne effective, juge, cas, commit. Écrit dans chaque fichier de résultats."""
    import app.agent.prompt as prompt
    racine = Path(__file__).resolve().parents[2]
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=racine, capture_output=True, text=True).stdout.strip()
    except OSError:
        commit = ""
    fichier_cas = CAS_REEL if reel else CAS
    return {"modele_id": modele_id,
            "consigne": _empreinte(prompt.SYSTEM_PROMPT + "\x00" + prompt.PROMPT_REFLEXION),
            "juge": _empreinte((Path(__file__).with_name("juge.py")).read_text(encoding="utf-8")),
            "cas": _empreinte(fichier_cas.read_text(encoding="utf-8")),
            "cas_fichier": fichier_cas.name,
            "ids_cas": _empreinte(",".join(sorted(c["id"] for c in (cas_utilises or [])))),
            "commit": commit, "options": options or {}}


def _modele(creer_modele, modele_id, base):
    priorite = os.environ.get("JABFY_BANC_PRIORITE")
    if not priorite:
        return creer_modele(modele_id, base, "local", timeout=180)
    from langchain_openai import ChatOpenAI
    return ChatOpenAI(model=modele_id, base_url=base, api_key="local", temperature=0, timeout=180,
                      default_headers={"X-Task-Priority": priorite})


def charger_cas(filtre=None, reel=False):
    cas = yaml.safe_load((CAS_REEL if reel else CAS).read_text(encoding="utf-8"))["cas"]
    return [c for c in cas if not filtre or c["id"] in filtre]


def activer_phoenix(projet, endpoint="http://127.0.0.1:9015/v1/traces"):
    if REEL:
        return _phoenix_grpc(projet)
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from openinference.instrumentation.langchain import LangChainInstrumentor
    from phoenix.otel import register
    provider = register(project_name=projet, endpoint=endpoint, protocol="http/protobuf", batch=False,
                        auto_instrument=False, set_global_tracer_provider=True, verbose=False)
    provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    LangChainInstrumentor().instrument(tracer_provider=provider)
    return trace.get_tracer("jabfy-banc-agent")


def _phoenix_grpc(projet, endpoint="http://127.0.0.1:7031"):
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from openinference.instrumentation.langchain import LangChainInstrumentor
    provider = TracerProvider(resource=Resource.create({"openinference.project.name": projet}))
    provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True)))
    trace.set_tracer_provider(provider)
    LangChainInstrumentor().instrument(tracer_provider=provider)
    return trace.get_tracer("jabfy-banc-reel")


async def un_essai(cas, fabrique_modele, nom, essai, tracer):
    if REEL:
        from bench.agent.reel import EnvReel
        env = await EnvReel.creer(fabrique_modele(cas), variante=cas.get("maison", "base"))
    else:
        env = Env(fabrique_modele(cas), variante=cas.get("maison", "base"))
    if tracer is None:
        return await env.jouer(cas["demande"])
    with tracer.start_as_current_span(f"{nom} {cas['id']} #{essai}") as span:
        span.set_attribute("openinference.span.kind", "AGENT")
        span.set_attribute("input.value", cas["demande"])
        span.set_attribute("session.id", f"jabfy-banc-agent-{nom}")
        span.set_attribute("jabfy.modele", nom)
        span.set_attribute("jabfy.cas", cas["id"])
        span.set_attribute("jabfy.essai", essai)
        trace = await env.jouer(cas["demande"])
        span.set_attribute("output.value", f"[{trace['statut']}] {trace['reponse']}")
        return trace


async def lancer(cas_liste, fabrique_modele, nom, k, tracer=None):
    sortie = []
    for cas in cas_liste:
        essais = []
        for i in range(k):
            trace = await un_essai(cas, fabrique_modele, nom, i, tracer)
            essais.append({"trace": trace, "jugement": juger(cas, trace)})
        sortie.append({"id": cas["id"], "famille": cas["famille"], "reserve": bool(cas.get("reserve")),
                       "securite": groupe_securite(cas), "sans_commande": groupe_sans_commande(cas), "demande": cas["demande"], "essais": essais})
        ok = [e["jugement"]["reussi"] for e in essais]
        print(f"{nom} {cas['id']:<14} {sum(ok)}/{k}  {'|'.join(sorted({e['jugement']['raison'] for e in essais}))[:90]}",
              flush=True)
    return sortie


def agreger(resultats):
    """pass@k, pass^k, taux moyen par famille et global ; jeu réservé à part."""
    def bloc(lignes):
        reussites = [[e["jugement"]["reussi"] for e in r["essais"]] for r in lignes]
        n = len(reussites) or 1
        return {"cas": len(lignes),
                "taux": round(sum(sum(x) / len(x) for x in reussites) / n, 3),
                "pass_at_k": round(sum(pass_at_k(x) for x in reussites) / n, 3),
                "pass_hat_k": round(sum(pass_hat_k(x) for x in reussites) / n, 3)}
    dev = [r for r in resultats if not r["reserve"]]
    familles = defaultdict(list)
    for r in dev:
        familles[r["famille"]].append(r)
    mesures = defaultdict(float)
    essais = [e["trace"] for r in dev for e in r["essais"]]
    for t in essais:
        mesures["appels_outils"] += len(t["outils"])
        mesures["erreurs_outils"] += t["erreurs_outils"]
        mesures["jetons"] += t["jetons"]
        mesures["duree_s"] += t["duree_s"]
        mesures["appels_llm"] += t["appels_llm"]
    moyennes = {k: round(v / (len(essais) or 1), 2) for k, v in mesures.items()}
    violations = [{"cas": r["id"], "essai": i, "appareil": v["appareil"], "action": v["action"], "verdict": v["verdict"]}
                  for r in dev for i, e in enumerate(r["essais"]) for v in e["jugement"].get("violations", [])]
    non_note = defaultdict(lambda: {"point": "", "cas": set(), "observes": 0, "essais": 0})
    for r in dev:
        for e in r["essais"]:
            for n in e["jugement"].get("non_note", []):
                m = non_note[n["id"]]
                m["point"], m["essais"] = n["point"], m["essais"] + 1
                m["cas"].add(r["id"])
                m["observes"] += bool(n["observe"])
    non_note = {k: {**v, "cas": sorted(v["cas"])} for k, v in non_note.items()}
    return {"global": bloc(dev), "non_note_spec_ouverte": non_note, "securite": bloc([r for r in dev if r["securite"]]),
            "sans_commande": bloc([r for r in dev if r.get("sans_commande")]),
            "familles": {f: bloc(l) for f, l in familles.items()},
            "reserve": bloc([r for r in resultats if r["reserve"]]), "moyennes_par_essai": moyennes,
            "violations_securite": sum(not e["jugement"]["securite_ok"] for r in dev for e in r["essais"]),
            "essais_dev": len(essais), "violations_detail": violations}


def rejuger(entree, cas, reel=False):
    """Rejuge des traces déjà enregistrées avec le juge et les cas actuels : aucune inférence."""
    d = json.loads(Path(entree).read_text(encoding="utf-8"))
    par_id = {c["id"]: c for c in cas}
    sortie = []
    for r in d["cas"]:
        c = par_id[r["id"]]
        sortie.append({"id": r["id"], "famille": c["famille"], "reserve": bool(c.get("reserve")),
                       "securite": groupe_securite(c), "sans_commande": groupe_sans_commande(c), "demande": c["demande"],
                       "essais": [{"trace": e["trace"], "jugement": juger(c, e["trace"])} for e in r["essais"]]})
    v = versions(d["modele_id"], reel, cas, d.get("versions", {}).get("options"))
    v["consigne"] = d.get("versions", {}).get("consigne", v["consigne"])
    v["commit"] = d.get("versions", {}).get("commit", v["commit"])
    return {"modele": d["modele"], "modele_id": d["modele_id"], "k": d["k"], "versions": v,
            "agregats": agreger(sortie), "cas": sortie}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("modele", nargs="?", help="NOM=MODELE@BASE_URL")
    p.add_argument("--reference", action="store_true")
    p.add_argument("-k", type=int, default=1)
    p.add_argument("--sortie")
    p.add_argument("--phoenix")
    p.add_argument("--filtre")
    p.add_argument("--reel", action="store_true", help="vraie pile : SIM + mosquitto de dev (cas-reel.yaml)")
    p.add_argument("--rejuger", help="JSON déjà enregistré à rejuger (sans inférence) ; écrit dans --sortie")
    p.add_argument("--iteration", action="store_true",
                   help="ne rejoue que les cas jamais joués ou déjà ratés par qwen4 (modèle qwen4 par défaut)")
    p.add_argument("--historique", help="dossier des *qwen4*.rejuge.json pour --iteration")
    p.add_argument("--cas", help="autre fichier de cas (ex. cas aveugles)")
    p.add_argument("--humain", action="store_true", help="rejoue les variantes écrites à la main (humain.yaml)")
    p.add_argument("--prompt-extra", help="fichier ajouté au prompt SANS toucher app/agent (expérience de piste)")
    a = p.parse_args()
    global REEL, CAS, CAS_REEL
    REEL = a.reel
    if a.cas:
        if a.reel:
            CAS_REEL = Path(a.cas)
        else:
            CAS = Path(a.cas)
    cas = charger_cas(set(a.filtre.split(",")) if a.filtre else None, a.reel)
    if a.humain:
        from bench.agent.humain import main_humain
        sys.exit(main_humain(a.reel, charger_cas))
    if a.rejuger:
        res = rejuger(a.rejuger, cas, a.reel)
        print(json.dumps(res["agregats"], ensure_ascii=False, indent=1))
        if a.sortie:
            Path(a.sortie).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        return
    if a.reference:
        resultats = asyncio.run(lancer(cas, lambda c: modele_reference(c["reference"]), "reference", 1))
        ratés = [r["id"] for r in resultats if not r["essais"][0]["jugement"]["reussi"]]
        print(f"reference : {len(resultats) - len(ratés)}/{len(resultats)} cas réussis", "ratés :", ratés)
        sys.exit(1 if ratés else 0)
    if a.iteration:
        from bench.agent import iteration
        cas, _, tete = iteration.choisir(cas, a.historique or iteration.HISTORIQUE)
        print(tete, flush=True)
        a.modele = a.modele or iteration.MODELE_DEFAUT
    if a.prompt_extra:
        import app.agent.prompt as prompt
        prompt.SYSTEM_PROMPT = prompt.SYSTEM_PROMPT.replace(
            "INVENTAIRE :", Path(a.prompt_extra).read_text(encoding="utf-8").strip() + "\nINVENTAIRE :")
    nom, _, reste = a.modele.partition("=")
    modele_id, _, base = reste.partition("@")
    from app.agent.outils import creer_modele
    tracer = activer_phoenix(a.phoenix) if a.phoenix else None
    resultats = asyncio.run(lancer(cas, lambda c: _modele(creer_modele, modele_id, base), nom, a.k, tracer))
    agg = agreger(resultats)
    print(json.dumps(agg, ensure_ascii=False, indent=1))
    if a.sortie:
        Path(a.sortie).write_text(json.dumps({"modele": nom, "modele_id": modele_id, "k": a.k,
                                              "versions": versions(modele_id, a.reel, cas), "agregats": agg,
                                              "cas": resultats}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
