"""Page live de l'agent jabfy : une demande, l'agent en direct (nœuds, état, Guard, MQTT), la maison avant/après.

Un seul mode de flux : le core émet les événements de son vrai graphe (astream : tasks + updates, subgraphs) ;
ce service les relaie tels quels vers le navigateur (SSE), y ajoute les messages MQTT et l'état de la maison.
"""
import asyncio
import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

MODELES = ["qwen4", "lfm3-omni"]
PORTS_INTERDITS = {1894: "pile interdite (jabfy-prod)", 8091: "pile interdite (jabfy-prod)",
                   1899: "pile du banc", 8099: "pile du banc", 1893: "pile du banc", 8090: "pile du banc"}
VARIABLES = ["LIVE_CORE_URL", "LIVE_SIM_URL", "LIVE_MQTT", "LIVE_PORT", "LIVE_DATA"]
STATIC = Path(__file__).parent / "static"


def port_de(adresse: str) -> int | None:
    brut = adresse if "//" in adresse else f"//{adresse}"
    try:
        return urlparse(brut).port
    except ValueError:
        return None


def lire_config(env: dict[str, str]) -> dict[str, str]:
    manque = [v for v in VARIABLES if not env.get(v)]
    if manque:
        raise SystemExit(f"jabfy-live refuse de démarrer : variables absentes {manque} (aucun port par défaut).")
    config = {v: env[v] for v in VARIABLES}
    for nom in VARIABLES:
        port = port_de(config[nom]) if nom != "LIVE_DATA" else None
        if nom == "LIVE_PORT":
            port = int(config[nom])
        if port in PORTS_INTERDITS:
            raise SystemExit(f"jabfy-live refuse de démarrer : le port {port} ({nom}) est {PORTS_INTERDITS[port]}. "
                             "Cette page vise seulement la pile jabfy-live (1896, 8096, 8086).")
    return config


class Demande(BaseModel):
    texte: str = Field(min_length=1, max_length=4000)
    modele: str


def etats_maison(contexte: dict) -> dict:
    return {d["id"]: {"nom": d.get("name"), "etat": d.get("state")} for d in contexte.get("devices", [])}


def creer_app(config: dict[str, str]) -> FastAPI:
    app = FastAPI(title="jabfy-live")
    donnees = Path(config["LIVE_DATA"])
    donnees.mkdir(parents=True, exist_ok=True)
    runs: dict[str, dict] = {}
    boucle: dict = {}

    def ajouter(run: dict, kind: str, **data) -> None:
        run["events"].append({"i": len(run["events"]), "t": time.time(), "kind": kind, **data})

    def sur_mqtt(_c, _u, message) -> None:
        try:
            charge = json.loads(message.payload.decode())
        except (ValueError, UnicodeDecodeError):
            charge = message.payload.decode(errors="replace")
        for run in list(runs.values()):
            if run["actif"]:
                ajouter(run, "mqtt", topic=message.topic, payload=charge, commande=message.topic.endswith("/set"))

    def demarrer_mqtt() -> None:
        import paho.mqtt.client as mqtt
        hote, port = config["LIVE_MQTT"].rsplit(":", 1)
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        client.on_message = sur_mqtt
        client.on_connect = lambda c, *a: c.subscribe("zigbee2mqtt/#")
        client.connect_async(hote, int(port))
        client.loop_start()
        boucle["mqtt"] = client

    @app.on_event("startup")
    async def _demarrage() -> None:
        demarrer_mqtt()

    async def lire_maison() -> dict:
        async with httpx.AsyncClient(timeout=10) as http:
            reponse = await http.get(f"{config['LIVE_SIM_URL']}/api/ai/context")
            reponse.raise_for_status()
            return reponse.json()

    async def suivre(run: dict) -> None:
        index = 0
        try:
            async with httpx.AsyncClient(timeout=None) as http:
                for _ in range(50):
                    async with http.stream("GET", f"{config['LIVE_CORE_URL']}/runs/{run['id']}/events",
                                           params={"after": index}) as flux:
                        if flux.status_code == 404:
                            await asyncio.sleep(0.2)
                            continue
                        async for ligne in flux.aiter_lines():
                            if ligne.startswith("data: "):
                                evenement = json.loads(ligne[6:])
                                index = evenement["i"] + 1
                                ajouter(run, "agent", evt=evenement["kind"],
                                        **{k: v for k, v in evenement.items() if k not in ("i", "t", "kind")},
                                        t_core=evenement["t"])
                    break
            await asyncio.sleep(1.5)
        except Exception as exc:
            ajouter(run, "erreur", message=f"Flux de l'agent interrompu : {exc}")
        try:
            run["apres"] = etats_maison(await lire_maison())
            ajouter(run, "maison_apres", maison=run["apres"])
        except Exception as exc:
            ajouter(run, "erreur", message=f"État de la maison illisible : {exc}")
        run["actif"] = False
        ajouter(run, "termine")
        (donnees / f"{run['id']}.json").write_text(json.dumps(run, ensure_ascii=False, default=str))

    @app.get("/api/config")
    def api_config() -> dict:
        return {"pile": {"nom": "jabfy-live", "sim": config["LIVE_SIM_URL"], "core": config["LIVE_CORE_URL"],
                         "mqtt": config["LIVE_MQTT"]},
                "modeles": MODELES, "ports_refuses": sorted(PORTS_INTERDITS)}

    @app.get("/api/maison")
    async def api_maison() -> dict:
        try:
            return etats_maison(await lire_maison())
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"SIM injoignable : {exc}") from exc

    @app.post("/api/demande", status_code=202)
    async def api_demande(demande: Demande) -> dict:
        if demande.modele not in MODELES:
            raise HTTPException(400, f"Modèle inconnu, choix : {MODELES}")
        try:
            avant = etats_maison(await lire_maison())
            async with httpx.AsyncClient(timeout=15) as http:
                reponse = await http.post(f"{config['LIVE_CORE_URL']}/prompt",
                                          json={"model": demande.modele, "prompt": demande.texte})
                reponse.raise_for_status()
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"Pile jabfy-live injoignable : {exc}") from exc
        run_id = reponse.json()["prompt_id"]
        run = {"id": run_id, "texte": demande.texte, "modele": demande.modele, "debut": time.time(),
               "avant": avant, "apres": None, "actif": True, "events": []}
        ajouter(run, "maison_avant", maison=avant)
        runs[run_id] = run
        asyncio.create_task(suivre(run))
        return {"id": run_id}

    @app.get("/api/runs/{run_id}/flux")
    async def api_flux(run_id: str, after: int = 0) -> StreamingResponse:
        run = runs.get(run_id)
        fichier = donnees / f"{Path(run_id).name}.json"
        if run is None and fichier.exists():
            run = json.loads(fichier.read_text())
        if run is None:
            raise HTTPException(404, "Demande inconnue.")

        async def generer():
            index = after
            while True:
                for evenement in run["events"][index:]:
                    index = evenement["i"] + 1
                    yield f"data: {json.dumps(evenement, ensure_ascii=False, default=str)}\n\n"
                if not run["actif"] and index >= len(run["events"]):
                    return
                await asyncio.sleep(0.1)

        return StreamingResponse(generer(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/runs/{run_id}")
    def api_run(run_id: str) -> dict:
        if not re.fullmatch(r"[0-9a-f-]{36}", run_id):
            raise HTTPException(404, "Demande inconnue.")
        if run_id in runs:
            return runs[run_id]
        fichier = donnees / f"{run_id}.json"
        if not fichier.exists():
            raise HTTPException(404, "Demande inconnue.")
        return json.loads(fichier.read_text())

    @app.get("/api/historique")
    def api_historique() -> list[dict]:
        vus = {}
        for fichier in donnees.glob("*.json"):
            run = json.loads(fichier.read_text())
            vus[run["id"]] = run
        vus.update(runs)
        resume = [{"id": r["id"], "texte": r["texte"], "modele": r["modele"], "debut": r["debut"],
                   "actif": r["actif"]} for r in vus.values()]
        return sorted(resume, key=lambda r: r["debut"], reverse=True)

    @app.get("/", include_in_schema=False)
    def accueil() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    return app


def main() -> None:
    config = lire_config(dict(os.environ))
    uvicorn.run(creer_app(config), host="127.0.0.1", port=int(config["LIVE_PORT"]), log_level="info")


if __name__ == "__main__":
    main()
