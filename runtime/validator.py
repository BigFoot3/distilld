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


def classify_error(error: ValidationError) -> str:
    """Classe une ValidationError par cause : hors_enum, champ_manquant,
    mauvais_type, autre (selon le mot-clé de validation en échec)."""
    return {"enum": "hors_enum",
            "required": "champ_manquant",
            "type": "mauvais_type"}.get(error.validator, "autre")


def extra_fields(payload: object, schema: dict, prefix: str = "") -> list[str]:
    """Clés du payload absentes des properties du schéma (chemins pointés).

    Observation informative : ne fait jamais échouer la validation
    (pas d'additionalProperties: false dans les schémas).
    """
    if not isinstance(payload, dict) or "properties" not in schema:
        return []
    extras = []
    for key, value in payload.items():
        if key not in schema["properties"]:
            extras.append(prefix + key)
        else:
            extras.extend(extra_fields(value, schema["properties"][key],
                                       prefix + key + "."))
    return extras


def shadow_match_detail(payload: dict, promoted: dict,
                        method_correle: str | None = None) -> dict:
    """Valide un payload contre le schéma promu de son couple (method, rôle).

    Retourne {schema_match, echec_validation, cause_echec, champs_en_trop} :
    - match : schema_match=nom, champs_en_trop informatif (liste, souvent vide)
    - échec : echec_validation=nom, cause_echec dans {hors_enum, champ_manquant,
      mauvais_type, autre} ; json_invalide si le payload porte le marqueur _raw
      d'une sortie LLM non parsable (compté à part)
    - aucun schéma promu applicable : tout à None
    Ne lève jamais d'exception de validation : shadow strict.
    """
    detail = {"schema_match": None, "echec_validation": None,
              "cause_echec": None, "champs_en_trop": []}
    if "method" in payload:
        role, method, inner = "requete", payload["method"], payload.get("params")
    elif "result" in payload:
        role, method, inner = "reponse", method_correle, payload.get("result")
    else:
        return detail
    if method is None or (method, role) not in promoted:
        return detail
    nom, schema = promoted[(method, role)]
    try:
        validate(payload, schema)
        detail["schema_match"] = nom
        detail["champs_en_trop"] = extra_fields(payload, schema)
    except ValidationError as error:
        detail["echec_validation"] = nom
        # Sortie LLM non parsable (Phase 1) : comptée à part de la taxonomie
        if isinstance(inner, dict) and set(inner) == {"_raw"}:
            detail["cause_echec"] = "json_invalide"
        else:
            detail["cause_echec"] = classify_error(error)
    return detail


def shadow_match(payload: dict, promoted: dict,
                 method_correle: str | None = None) -> tuple[str | None, str | None]:
    """Valide un payload contre le schéma promu de son couple (method, rôle).

    Retourne (schema_match, echec_validation) :
    - (nom, None)  : le payload matche le schéma promu
    - (None, nom)  : un schéma promu existe mais la validation échoue
    - (None, None) : aucun schéma promu applicable
    Ne lève jamais d'exception de validation : shadow strict.
    """
    detail = shadow_match_detail(payload, promoted, method_correle)
    return detail["schema_match"], detail["echec_validation"]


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
    echecs_par_cause: Counter = Counter()
    champs_en_trop: Counter = Counter()
    echanges_total = 0
    echanges_complets = 0
    requete_matchee: dict = {}  # id -> la requête en attente a-t-elle matché ?

    for entry in entries:
        payload = entry.get("payload") or {}
        detail = shadow_match_detail(payload, promoted, entry.get("method_correle"))
        nom, echec = detail["schema_match"], detail["echec_validation"]
        messages_total += 1
        if nom is not None:
            messages_matches += 1
            matches_par_schema[nom] += 1
            champs_en_trop.update(detail["champs_en_trop"])
            # Estimation : un message matché coûterait ~longueur/4 tokens en prose
            tokens_economises += len(json.dumps(payload, ensure_ascii=False)) / 4
        if echec is not None:
            echecs_par_schema[echec] += 1
            echecs_par_cause[detail["cause_echec"]] += 1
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
        "echecs_par_cause": echecs_par_cause,
        "champs_en_trop": champs_en_trop,
        "echanges_total": echanges_total,
        "echanges_complets": echanges_complets,
    }
