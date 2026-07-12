"""Agent B synthétique (exécutant).

Serveur JSON-RPC mock : répond de façon déterministe par méthode,
avec des résultats structurellement stables (mêmes clés, valeurs
variables). Aucune clé API requise.

Mode live (env DISTILLD_LIVE=1, posé par `cli.py demo --live`) : les
result des 3 motifs sont rédigés par claude-haiku, les méthodes de
bruit restent mock. Aucune réparation des sorties LLM.
"""

import os
import random
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request

from agents.demo_a import (_budget_used, _live_client, _max_live_calls,
                           live_params)

# Racine du projet (parent de agents/)
ROOT = Path(__file__).resolve().parent.parent

# Prompts live de l'agent B : scénario métier en français, champs attendus
# nommés UNE fois, aucun exemple de valeur (Haiku choisit librement)
PROMPTS_B = {
    "file.convert": (
        "Tu es un agent exécutant. Tu viens de convertir un fichier. Rends "
        "compte du résultat : un statut, le nom du fichier produit, la durée "
        "du traitement en millisecondes. Réponds uniquement avec l'objet JSON "
        "du résultat, contenant les champs status, sortie et duree_ms. Aucun "
        "texte autour, pas de backticks."
    ),
    "task.status": (
        "Tu es un agent exécutant. On te demande où en est une tâche en "
        "cours. Réponds : l'identifiant de la tâche, son état, sa progression "
        "en pourcentage. Réponds uniquement avec l'objet JSON du résultat, "
        "contenant les champs task_id, etat et progression. Aucun texte "
        "autour, pas de backticks."
    ),
    "task.delegate": (
        "Tu es un agent exécutant. Tu viens d'accepter une tâche qu'on te "
        "délègue. Confirme : un statut, l'identifiant attribué à la tâche, la "
        "personne assignée. Réponds uniquement avec l'objet JSON du résultat, "
        "contenant les champs status, task_id et assignee. Aucun texte "
        "autour, pas de backticks."
    ),
}

# Mode live activé par cli.py demo --live via l'environnement du sous-processus
LIVE = os.environ.get("DISTILLD_LIVE") == "1"
# Vérification de la clé avant tout appel (exit 1 si absente), client unique
_client = _live_client() if LIVE else None

app = FastAPI(title="distilld demo agent B")

# Graine fixe distincte de celle de l'agent A, pour des réponses reproductibles
_rng = random.Random(7)


@app.post("/rpc")
async def rpc(request: Request) -> dict:
    """Répond à une requête JSON-RPC selon la méthode reçue."""
    body = await request.json()
    method = body.get("method", "")
    params = body.get("params", {})

    # Mode live : les result des 3 motifs sont rédigés par Haiku, tels quels
    if LIVE and method in PROMPTS_B:
        if _budget_used() >= _max_live_calls():
            print(f"Agent B : max_live_calls={_max_live_calls()} atteint, "
                  "réponse d'erreur JSON-RPC.", file=sys.stderr)
            return {"jsonrpc": "2.0", "id": body.get("id"),
                    "error": {"code": -32000,
                              "message": "budget live épuisé (max_live_calls)"}}
        result, _ = live_params(_client, "agent_b", method, PROMPTS_B[method])
        return {"jsonrpc": "2.0", "id": body.get("id"), "result": result}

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
