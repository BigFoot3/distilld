"""Agent B synthétique (exécutant).

Serveur JSON-RPC mock : répond de façon déterministe par méthode,
avec des résultats structurellement stables (mêmes clés, valeurs
variables). Aucune clé API requise.
"""

import random
import tomllib
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request

# Racine du projet (parent de agents/)
ROOT = Path(__file__).resolve().parent.parent

app = FastAPI(title="distilld demo agent B")

# Graine fixe distincte de celle de l'agent A, pour des réponses reproductibles
_rng = random.Random(7)


@app.post("/rpc")
async def rpc(request: Request) -> dict:
    """Répond à une requête JSON-RPC selon la méthode reçue."""
    body = await request.json()
    method = body.get("method", "")
    params = body.get("params", {})

    if method == "file.convert":
        base = params["source"].rsplit(".", 1)[0]
        result = {
            "status": "done",
            "sortie": f"{base}.{params['format_cible']}",
            "duree_ms": _rng.randint(50, 500),
        }
    elif method == "task.status":
        result = {
            "task_id": params["task_id"],
            "etat": _rng.choice(["en_cours", "termine"]),
            "progression": _rng.randint(0, 100),
        }
    elif method == "task.delegate":
        result = {
            "status": "accepted",
            "task_id": f"T-{_rng.randint(100, 999)}",
            "assignee": params["assignee"],
        }
    else:
        # Méthodes de bruit : accusé de réception générique
        result = {"status": "ok"}

    return {"jsonrpc": "2.0", "id": body.get("id"), "result": result}


if __name__ == "__main__":
    import uvicorn

    with open(ROOT / "config.toml", "rb") as f:
        config = tomllib.load(f)
    url = urlparse(config["proxy"]["agent_b_url"])
    uvicorn.run(app, host=url.hostname, port=url.port, log_level="warning")
