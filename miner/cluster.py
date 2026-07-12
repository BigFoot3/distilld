"""Regroupement des messages par similarité structurelle.

Lit les logs JSONL du proxy, normalise chaque payload en squelette
structurel (clés triées, valeurs variables remplacées par leur type
JSON) et regroupe par clé (direction, method, squelette).

Les réponses JSON-RPC ne portent pas de champ method : le proxy écrit
le champ method_correle sur chaque ligne de réponse au moment du relais.
"""

import json
from pathlib import Path


def skeleton(value):
    """Squelette structurel d'une valeur JSON.

    Les dicts gardent leurs clés (triées), les valeurs feuilles sont
    remplacées par leur type JSON : c'est la normalisation qui extrait
    les valeurs variables (nombres, chemins, identifiants).
    """
    if isinstance(value, dict):
        return {key: skeleton(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [skeleton(item) for item in value]
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if value is None:
        return "null"
    return "string"


def load_entries(logs_dir: Path) -> list[dict]:
    """Charge toutes les lignes JSONL du répertoire de logs, dans l'ordre."""
    entries = []
    for path in sorted(logs_dir.glob("*.jsonl")):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    entries.append(json.loads(line))
    return entries


def classify(entry: dict) -> tuple[str, str] | None:
    """Détermine (rôle, method) d'une ligne de log, ou None si inclassable.

    Les requêtes portent leur method ; les réponses portent le champ
    method_correle écrit par le proxy au moment du relais.
    """
    payload = entry.get("payload") or {}
    if "method" in payload:
        return "requete", payload["method"]
    if "result" in payload and entry.get("method_correle") is not None:
        return "reponse", entry["method_correle"]
    return None  # payload hors JSON-RPC ou réponse orpheline : ignoré (mode shadow)


def cluster_entries(entries: list[dict]) -> dict[tuple, dict]:
    """Regroupe les payloads par clé (direction, method, squelette).

    Retourne un dict clé -> {direction, method, role, payloads}.
    """
    clusters: dict[tuple, dict] = {}
    for entry in entries:
        classification = classify(entry)
        if classification is None:
            continue
        role, method = classification
        payload = entry["payload"]
        key = (entry["direction"], method,
               json.dumps(skeleton(payload), sort_keys=True, ensure_ascii=False))
        cluster = clusters.setdefault(key, {
            "direction": entry["direction"],
            "method": method,
            "role": role,
            "payloads": [],
        })
        cluster["payloads"].append(payload)
    return clusters
