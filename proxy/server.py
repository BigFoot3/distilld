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

from runtime.validator import index_promoted, shadow_match

# Racine du projet (parent de proxy/)
ROOT = Path(__file__).resolve().parent.parent

with open(ROOT / "config.toml", "rb") as f:
    CONFIG = tomllib.load(f)

LOGS_DIR = ROOT / CONFIG["store"]["logs_dir"]
LOGS_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / "exchanges.jsonl"
SCHEMAS_PATH = ROOT / CONFIG["store"]["schemas_path"]

app = FastAPI(title="distilld proxy")


def load_promoted_index() -> dict:
    """Recharge les schémas promus à chaque échange (fichier petit, toujours à jour).

    Shadow strict : un store absent ou illisible ne bloque jamais le relais.
    """
    try:
        with open(SCHEMAS_PATH, encoding="utf-8") as f:
            return index_promoted(json.load(f).get("schemas", {}))
    except (OSError, json.JSONDecodeError):
        return {}


def log_message(direction: str, source: str, cible: str, payload: dict,
                latence_ms: float, schema_match: str | None = None,
                echec_validation: str | None = None,
                method_correle: str | None = None) -> None:
    """Écrit une ligne JSONL par message observé (mode shadow : observation seule)."""
    line = {
        "ts": time.time(),
        "direction": direction,
        "agent_source": source,
        "agent_cible": cible,
        "payload": payload,
        "schema_match": schema_match,
        "echec_validation": echec_validation,
        "latence_ms": round(latence_ms, 2),
    }
    # Uniquement sur les lignes de réponse : method de la requête corrélée
    if method_correle is not None:
        line["method_correle"] = method_correle
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


async def forward(payload: dict, source: str, cible: str, target_url: str) -> dict:
    """Relaie le payload JSON-RPC vers l'agent cible, journalise l'aller et le retour."""
    start = time.perf_counter()
    async with httpx.AsyncClient() as client:
        response = await client.post(target_url, json=payload, timeout=30.0)
    latence_ms = (time.perf_counter() - start) * 1000
    reply = response.json()

    # Validation shadow contre les schémas promus : compte et journalise
    # les échecs, ne bloque jamais le relais
    method = payload.get("method")
    try:
        promoted = load_promoted_index()
        req_match, req_echec = shadow_match(payload, promoted)
        rep_match, rep_echec = shadow_match(reply, promoted, method_correle=method)
    except Exception:
        req_match = req_echec = rep_match = rep_echec = None

    # Aller : message de l'agent source vers la cible
    log_message(f"{source}->{cible}", source, cible, payload, latence_ms,
                schema_match=req_match, echec_validation=req_echec)
    # Retour : réponse de la cible vers la source, corrélée à sa requête
    log_message(f"{cible}->{source}", cible, source, reply, latence_ms,
                schema_match=rep_match, echec_validation=rep_echec,
                method_correle=method)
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
