"""Tests du miner, de la promotion automatique et de la validation shadow.

Quatre cas : nominal, sous le seuil de promotion, bruit, garde-fou enum.
Les entrées de log sont construites en mémoire au format exact des
lignes JSONL du proxy (method_correle inclus sur les réponses).
"""

import copy
import random
import tomllib
from pathlib import Path

import pytest

from jsonschema import ValidationError

from agents.demo_a import MOTIFS, generate_messages
from miner.schema_gen import mine_schemas
from runtime.validator import (classify_error, compute_metrics, index_promoted,
                               shadow_match, shadow_match_detail)
from traffic.generate import MOTIF_METHODS

ROOT = Path(__file__).resolve().parent.parent

with open(ROOT / "config.toml", "rb") as f:
    CONFIG = tomllib.load(f)

MOTIF_ATTENDUS = {(method, role)
                  for method in MOTIF_METHODS
                  for role in ("requete", "reponse")}


def make_response(msg: dict) -> dict:
    """Réponse mock structurellement stable par méthode (mêmes clés que demo_b)."""
    method, params = msg["method"], msg["params"]
    if method == "file.convert":
        result = {"status": "done", "sortie": "sortie.pdf", "duree_ms": 120}
    elif method == "task.status":
        result = {"task_id": params["task_id"], "etat": "termine", "progression": 80}
    elif method == "task.delegate":
        result = {"status": "accepted", "task_id": "T-500", "assignee": params["assignee"]}
    else:
        result = {"status": "ok"}
    return {"jsonrpc": "2.0", "id": msg["id"], "result": result}


def make_entries(messages: list[dict]) -> list[dict]:
    """Simule les lignes JSONL du proxy pour une liste de requêtes."""
    entries = []
    for msg in messages:
        entries.append({"ts": 0.0, "direction": "agent_a->agent_b",
                        "agent_source": "agent_a", "agent_cible": "agent_b",
                        "payload": msg, "schema_match": None,
                        "echec_validation": None, "latence_ms": 1.0})
        entries.append({"ts": 0.0, "direction": "agent_b->agent_a",
                        "agent_source": "agent_b", "agent_cible": "agent_a",
                        "payload": make_response(msg), "schema_match": None,
                        "echec_validation": None, "latence_ms": 1.0,
                        "method_correle": msg["method"]})
    return entries


@pytest.fixture(scope="module")
def store_nominal() -> dict:
    """Schémas minés sur le trafic nominal de la Phase 2 (50 échanges)."""
    entries = make_entries(generate_messages(50, 0.10))
    return mine_schemas(entries, CONFIG, {})


def test_nominal_motifs_promus_et_taux_positif(store_nominal):
    """Cas nominal : 3 motifs appariés promus, taux de compilation > 0."""
    schemas = store_nominal["schemas"]
    assert len(schemas) == 6
    assert all(entry["statut"] == "promu" for entry in schemas.values())
    # Appariement : chaque motif a son schéma requête ET son schéma réponse
    assert {(e["motif"], e["role"]) for e in schemas.values()} == MOTIF_ATTENDUS

    entries = make_entries(generate_messages(50, 0.10))
    m = compute_metrics(entries, index_promoted(schemas))
    assert m["messages_matches"] > 0
    assert m["messages_matches"] == 90  # 100 messages - 10 lignes de bruit
    assert m["echanges_complets"] == 45  # 50 échanges - 5 échanges de bruit
    assert m["tokens_economises"] > 0
    assert sum(m["echecs_par_schema"].values()) == 0


def test_sous_le_seuil_candidats_sans_promotion():
    """Trafic tronqué : 3 occurrences par motif.

    min_occurrences est abaissé à 3 pour que la génération ait lieu ;
    les seuils de promotion restent ceux de config.toml, donc
    3 validations < min_validations=10 : candidats, aucun promu.
    """
    config = copy.deepcopy(CONFIG)
    config["miner"]["min_occurrences"] = 3

    rng = random.Random(1)
    messages = [builder(rng) for builder in MOTIFS for _ in range(3)]
    for i, msg in enumerate(messages, start=1):
        msg["jsonrpc"] = "2.0"
        msg["id"] = i

    schemas = mine_schemas(make_entries(messages), config, {})["schemas"]
    assert schemas  # candidats présents
    assert all(entry["statut"] == "candidat" for entry in schemas.values())
    assert all(entry["compteurs"]["validations"] == 3 for entry in schemas.values())
    # Et avec les seuils par défaut (min_occurrences=5), rien n'est généré
    assert mine_schemas(make_entries(messages), CONFIG, {})["schemas"] == {}


def test_bruit_sans_schema_ni_match(store_nominal):
    """Bruit : les 5 méthodes rares ne génèrent aucun schéma et ne matchent rien."""
    messages = generate_messages(50, 0.10)
    bruit = [msg for msg in messages if msg["method"] not in MOTIF_METHODS]
    assert len(bruit) == 5

    # Le bruit seul ne produit aucun schéma (1 occurrence < min_occurrences=5)
    assert mine_schemas(make_entries(bruit), CONFIG, {})["schemas"] == {}

    # Aucun schéma miné sur le trafic complet ne référence une méthode de bruit
    schemas = store_nominal["schemas"]
    methodes_bruit = {msg["method"] for msg in bruit}
    assert not methodes_bruit & {entry["motif"] for entry in schemas.values()}

    # Et les messages de bruit ne matchent aucun schéma promu (ni échec compté)
    promoted = index_promoted(schemas)
    for entry in make_entries(bruit):
        assert shadow_match(entry["payload"], promoted,
                            entry.get("method_correle")) == (None, None)


def test_garde_fou_enum_echec_compte_sans_blocage(store_nominal):
    """Une valeur hors enum échoue la validation, est comptée, sans jamais lever."""
    promoted = index_promoted(store_nominal["schemas"])
    # "urgente" est hors de l'enum priorite ["basse", "haute", "normale"]
    invalide = {"jsonrpc": "2.0", "id": 999, "method": "file.convert",
                "params": {"source": "notes.md", "format_cible": "pdf",
                           "priorite": "urgente"}}

    # shadow_match ne lève pas : il retourne l'échec (shadow strict)
    assert shadow_match(invalide, promoted) == (None, "file.convert.requete")

    entries = make_entries(generate_messages(50, 0.10))
    entries.append({"ts": 0.0, "direction": "agent_a->agent_b",
                    "agent_source": "agent_a", "agent_cible": "agent_b",
                    "payload": invalide, "schema_match": None,
                    "echec_validation": None, "latence_ms": 1.0})
    m = compute_metrics(entries, promoted)
    # L'échec est compté sur le bon schéma et le reste du trafic est intact
    assert m["echecs_par_schema"]["file.convert.requete"] == 1
    assert m["messages_matches"] == 90
    assert m["messages_total"] == 101


def test_classification_causes_echec(store_nominal):
    """Taxonomie des échecs : chaque cause est classée depuis la ValidationError,
    sans appel API. Le marqueur _raw (sortie LLM non parsable) est compté à part."""
    # Unitaire : mapping mot-clé de validation -> cause
    assert classify_error(ValidationError("x", validator="enum")) == "hors_enum"
    assert classify_error(ValidationError("x", validator="required")) == "champ_manquant"
    assert classify_error(ValidationError("x", validator="type")) == "mauvais_type"
    assert classify_error(ValidationError("x", validator="minimum")) == "autre"

    promoted = index_promoted(store_nominal["schemas"])

    def detail(payload, method_correle=None):
        return shadow_match_detail(payload, promoted, method_correle)

    # hors_enum : valeur hors de l'enum priorite
    d = detail({"jsonrpc": "2.0", "id": 1, "method": "file.convert",
                "params": {"source": "notes.md", "format_cible": "pdf",
                           "priorite": "urgente"}})
    assert (d["echec_validation"], d["cause_echec"]) == ("file.convert.requete", "hors_enum")

    # champ_manquant : params sans le champ requis source
    d = detail({"jsonrpc": "2.0", "id": 2, "method": "file.convert",
                "params": {"format_cible": "pdf", "priorite": "basse"}})
    assert (d["echec_validation"], d["cause_echec"]) == ("file.convert.requete", "champ_manquant")

    # mauvais_type : task_id entier au lieu de string
    d = detail({"jsonrpc": "2.0", "id": 3, "method": "task.status",
                "params": {"task_id": 123}})
    assert (d["echec_validation"], d["cause_echec"]) == ("task.status.requete", "mauvais_type")

    # json_invalide : marqueur _raw d'une sortie LLM non parsable, compté à part
    d = detail({"jsonrpc": "2.0", "id": 4, "method": "file.convert",
                "params": {"_raw": "```json pas fini"}})
    assert (d["echec_validation"], d["cause_echec"]) == ("file.convert.requete", "json_invalide")

    # champs_en_trop : clé hors properties, informatif, ne fait pas échouer
    d = detail({"jsonrpc": "2.0", "id": 5, "method": "file.convert",
                "params": {"source": "notes.md", "format_cible": "pdf",
                           "priorite": "basse", "urgence": "haute"}})
    assert d["schema_match"] == "file.convert.requete"
    assert d["echec_validation"] is None
    assert d["champs_en_trop"] == ["params.urgence"]
