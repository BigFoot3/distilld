"""Validation shadow contre les schémas promus + calcul des métriques.

Jamais bloquant : un échec de validation est compté et journalisé,
le message est relayé tel quel. La promotion d'un schéma ne change
que le reporting, pas le routage.
"""

import json
from collections import Counter

from jsonschema import ValidationError, validate


def index_promoted(schemas: dict) -> dict[tuple[str, str], tuple[str, dict]]:
    """Indexe les schémas promus par (method, rôle) -> (nom, schema)."""
    return {(entry["motif"], entry["role"]): (nom, entry["schema"])
            for nom, entry in schemas.items() if entry["statut"] == "promu"}


def shadow_match(payload: dict, promoted: dict,
                 method_correle: str | None = None) -> tuple[str | None, str | None]:
    """Valide un payload contre le schéma promu de son couple (method, rôle).

    Retourne (schema_match, echec_validation) :
    - (nom, None)  : le payload matche le schéma promu
    - (None, nom)  : un schéma promu existe mais la validation échoue
    - (None, None) : aucun schéma promu applicable
    Ne lève jamais d'exception de validation : shadow strict.
    """
    if "method" in payload:
        role, method = "requete", payload["method"]
    elif "result" in payload:
        role, method = "reponse", method_correle
    else:
        return None, None
    if method is None or (method, role) not in promoted:
        return None, None
    nom, schema = promoted[(method, role)]
    try:
        validate(payload, schema)
        return nom, None
    except ValidationError:
        return None, nom


def compute_metrics(entries: list[dict], promoted: dict) -> dict:
    """Rejoue la validation shadow sur l'historique et agrège les métriques.

    Un échange complet est compté quand la requête ET sa réponse
    (appariées par id, dans l'ordre des logs) matchent toutes deux
    un schéma promu.
    """
    messages_total = 0
    messages_matches = 0
    tokens_economises = 0.0
    matches_par_schema: Counter = Counter()
    echecs_par_schema: Counter = Counter()
    echanges_total = 0
    echanges_complets = 0
    requete_matchee: dict = {}  # id -> la requête en attente a-t-elle matché ?

    for entry in entries:
        payload = entry.get("payload") or {}
        nom, echec = shadow_match(payload, promoted, entry.get("method_correle"))
        messages_total += 1
        if nom is not None:
            messages_matches += 1
            matches_par_schema[nom] += 1
            # Estimation : un message matché coûterait ~longueur/4 tokens en prose
            tokens_economises += len(json.dumps(payload, ensure_ascii=False)) / 4
        if echec is not None:
            echecs_par_schema[echec] += 1
        if "method" in payload:
            requete_matchee[payload.get("id")] = nom is not None
        elif "result" in payload:
            echanges_total += 1
            if requete_matchee.pop(payload.get("id"), False) and nom is not None:
                echanges_complets += 1

    return {
        "messages_total": messages_total,
        "messages_matches": messages_matches,
        "tokens_economises": tokens_economises,
        "matches_par_schema": matches_par_schema,
        "echecs_par_schema": echecs_par_schema,
        "echanges_total": echanges_total,
        "echanges_complets": echanges_complets,
    }
