"""Scénario de trafic synthétique.

Envoie 50 échanges JSON-RPC de l'agent A vers l'agent B à travers le
proxy : 3 motifs récurrents + ~10 % de bruit (méthodes rares).
"""

import collections
import tomllib
from pathlib import Path

import httpx

from agents.demo_a import SEED, generate_messages

# Racine du projet (parent de traffic/)
ROOT = Path(__file__).resolve().parent.parent

# Noms des méthodes des 3 motifs récurrents (pour distinguer le bruit à l'affichage)
MOTIF_METHODS = {"file.convert", "task.status", "task.delegate"}


def run_scenario(total: int = 50, noise_ratio: float = 0.10, live: bool = False,
                 seed: int = SEED) -> collections.Counter:
    """Joue le scénario à travers le proxy et retourne la répartition par méthode."""
    with open(ROOT / "config.toml", "rb") as f:
        config = tomllib.load(f)
    proxy_url = f"http://{config['proxy']['host']}:{config['proxy']['port']}/a2b"

    messages = generate_messages(total, noise_ratio, live, seed)
    with httpx.Client(timeout=30.0) as client:
        for msg in messages:
            client.post(proxy_url, json=msg)

    return collections.Counter(msg["method"] for msg in messages)


def print_distribution(compteur: collections.Counter) -> None:
    """Affiche la répartition des messages générés, motifs puis bruit."""
    total = sum(compteur.values())
    bruit = {m: n for m, n in compteur.items() if m not in MOTIF_METHODS}
    print(f"\nRépartition des {total} messages générés :")
    print("  Motifs récurrents :")
    for method in sorted(MOTIF_METHODS):
        print(f"    {method:<15} {compteur[method]}")
    print(f"  Bruit ({sum(bruit.values())} messages, {sum(bruit.values()) / total:.0%}) :")
    for method, n in sorted(bruit.items()):
        print(f"    {method:<15} {n}")
