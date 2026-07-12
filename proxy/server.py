"""Proxy shadow JSON-RPC.

Relaie le trafic entre l'agent A et l'agent B sans jamais bloquer,
modifier ni réécrire un message. Chaque message observé (aller et
retour) est journalisé en JSONL dans store/logs/.
"""

import json
import time
import tomllib
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

# Racine du projet (parent de proxy/)
ROOT = Path(__file__).resolve().parent.parent

with open(ROOT / "config.toml", "rb") as f:
    CONFIG = tomllib.load(f)

LOGS_DIR = ROOT / CONFIG["store"]["logs_dir"]
LOGS_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / "exchanges.jsonl"

app = FastAPI(title="distilld proxy")


def log_message(direction: str, source: str, cible: str, payload: dict,
                latence_ms: float, schema_match: str | None = None) -> None:
    """Écrit une ligne JSONL par message observé (mode shadow : observation seule)."""
    line = {
        "ts": time.time(),
        "direction": direction,
        "agent_source": source,
        "agent_cible": cible,
        "payload": payload,
        "schema_match": schema_match,
        "latence_ms": round(latence_ms, 2),
    }
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


async def forward(payload: dict, source: str, cible: str, target_url: str) -> dict:
    """Relaie le payload JSON-RPC vers l'agent cible, journalise l'aller et le retour."""
    start = time.perf_counter()
    async with httpx.AsyncClient() as client:
        response = await client.post(target_url, json=payload, timeout=30.0)
    latence_ms = (time.perf_counter() - start) * 1000
    reply = response.json()
    # Aller : message de l'agent source vers la cible
    log_message(f"{source}->{cible}", source, cible, payload, latence_ms)
    # Retour : réponse de la cible vers la source
    log_message(f"{cible}->{source}", cible, source, reply, latence_ms)
    return reply


@app.post("/a2b")
async def a_to_b(request: Request) -> JSONResponse:
    """Passthrough d'un message JSON-RPC de l'agent A vers l'agent B."""
    payload = await request.json()
    reply = await forward(payload, "agent_a", "agent_b", CONFIG["proxy"]["agent_b_url"])
    return JSONResponse(reply)


@app.post("/b2a")
async def b_to_a(request: Request) -> JSONResponse:
    """Passthrough d'un message JSON-RPC de l'agent B vers l'agent A."""
    payload = await request.json()
    reply = await forward(payload, "agent_b", "agent_a", CONFIG["proxy"]["agent_a_url"])
    return JSONResponse(reply)
