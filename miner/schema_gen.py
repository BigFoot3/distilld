"""Génération de JSON Schema par cluster + score de confiance + promotion.

GenSON fait l'inférence de schéma brute ; ce module garde la
responsabilité du raffinement aval (enum sur les champs string peu
variables, règle anti-sur-généralisation) et du score de confiance
calculé par validation contre le trafic historique. Les champs
numériques restent en type simple, sans bornes inférées.
"""

import time

from genson import SchemaBuilder
from jsonschema import ValidationError, validate

from miner.cluster import classify, cluster_entries


def infer_raw_schema(payloads: list[dict]) -> dict:
    """Inférence brute du JSON Schema d'un cluster via GenSON."""
    builder = SchemaBuilder()
    for payload in payloads:
        builder.add_object(payload)
    schema = builder.to_schema()
    # GenSON émet un $schema ("…/schema#") que jsonschema ne résout pas
    # (DeprecationWarning, erreur à terme) : on le retire, la validation
    # utilise alors le draft courant
    schema.pop("$schema", None)
    return schema


def collect_string_values(payloads: list[dict]) -> dict[tuple, list[str]]:
    """Recense les valeurs observées de chaque champ string, par chemin de clés."""
    values: dict[tuple, list[str]] = {}

    def walk(value, path):
        if isinstance(value, dict):
            for key, sub in value.items():
                walk(sub, path + (key,))
        elif isinstance(value, str):
            values.setdefault(path, []).append(value)

    for payload in payloads:
        walk(payload, ())
    return values


def refine_enums(schema: dict, values_by_path: dict, enum_max_values: int,
                 enum_ratio_max: float, path: tuple = ()) -> dict:
    """Raffine en enum les champs string peu variables.

    Règle anti-sur-généralisation : enum si valeurs distinctes
    <= enum_max_values ET distinctes/occurrences <= enum_ratio_max.
    Sinon le champ reste en "type": "string".
    """
    if schema.get("type") == "object":
        for key, sub in schema.get("properties", {}).items():
            refine_enums(sub, values_by_path, enum_max_values, enum_ratio_max, path + (key,))
    elif schema.get("type") == "string":
        observed = values_by_path.get(path, [])
        distinct = sorted(set(observed))
        if observed and len(distinct) <= enum_max_values \
                and len(distinct) / len(observed) <= enum_ratio_max:
            schema["enum"] = distinct
    return schema


def count_validations(schema: dict, payloads: list[dict]) -> tuple[int, int]:
    """Compte (valides, echecs) du schéma contre une liste de payloads."""
    valides = echecs = 0
    for payload in payloads:
        try:
            validate(payload, schema)
            valides += 1
        except ValidationError:
            echecs += 1
    return valides, echecs


def mine_schemas(entries: list[dict], config: dict, existing: dict) -> dict:
    """Pipeline complet : clustering, génération, score, promotion automatique.

    Retourne le nouveau contenu de schemas.json. Les schémas marqués
    "manuel" (promote/demote CLI) gardent leur statut.
    """
    miner_cfg = config["miner"]
    promo_cfg = config["promotion"]

    clusters = cluster_entries(entries)

    # Population historique par (rôle, method), tous squelettes confondus :
    # c'est la base du score de confiance de chaque schéma
    historique: dict[tuple, list[dict]] = {}
    for entry in entries:
        classification = classify(entry)
        if classification is not None:
            historique.setdefault(classification, []).append(entry["payload"])

    schemas: dict[str, dict] = {}
    for cluster in clusters.values():
        payloads = cluster["payloads"]
        if len(payloads) < miner_cfg["min_occurrences"]:
            continue  # motif trop rare (bruit) : pas de schéma

        schema = infer_raw_schema(payloads)
        refine_enums(schema, collect_string_values(payloads),
                     miner_cfg["enum_max_values"], miner_cfg["enum_ratio_max"])

        # Score de confiance : validation contre TOUT l'historique du même
        # couple (rôle, method), y compris les variantes structurelles
        population = historique[(cluster["role"], cluster["method"])]
        valides, echecs = count_validations(schema, population)
        confiance = valides / (valides + echecs) if (valides + echecs) else 0.0

        promu = (valides >= promo_cfg["min_validations"]
                 and confiance >= promo_cfg["seuil_confiance"])

        # Nom apparié : un motif complet = <method>.requete + <method>.reponse
        nom = f"{cluster['method']}.{cluster['role']}"
        while nom in schemas:
            nom += "-bis"  # variante structurelle du même couple (rôle, method)

        ancien = existing.get(nom, {})
        statut = "promu" if promu else "candidat"
        if ancien.get("manuel"):
            statut = ancien["statut"]  # surcharge manuelle : le statut est figé

        schemas[nom] = {
            "motif": cluster["method"],
            "role": cluster["role"],
            "direction": cluster["direction"],
            "statut": statut,
            "manuel": ancien.get("manuel", False),
            "confiance": round(confiance, 4),
            "compteurs": {
                "occurrences": len(payloads),
                "validations": valides,
                "echecs": echecs,
            },
            "genere_ts": time.time(),
            "schema": schema,
        }

    return {"schemas": schemas}
