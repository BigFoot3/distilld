"""Agent A synthétique (planificateur).

Mode mock par défaut : génère des requêtes JSON-RPC 2.0 valides
("method" string + "params" objet) à partir de templates déterministes
avec variables aléatoires. Aucune clé API requise.

Mode live optionnel : reformule les descriptions de tâche via l'API
Anthropic (claude-haiku). Exige ANTHROPIC_API_KEY et le paquet
anthropic (extra [live]) ; sinon erreur claire et arrêt propre.
"""

import os
import random
import sys

# Graine fixe : le scénario mock est reproductible d'une exécution à l'autre
SEED = 42

# Modèle utilisé uniquement en mode live
LIVE_MODEL = "claude-haiku-4-5"

# Valeurs variables injectées dans les templates des 3 motifs récurrents
FICHIERS = ["rapport.docx", "photo.png", "budget.xlsx", "notes.md", "slides.pptx", "logo.svg"]
FORMATS = ["pdf", "png", "txt", "html"]
PRIORITES = ["basse", "normale", "haute"]
ASSIGNEES = ["worker-1", "worker-2", "worker-3"]
DEADLINES = ["2026-07-15", "2026-07-20", "2026-08-01", "2026-08-15"]
TACHES = [
    "compresser les images du dossier assets",
    "resumer le document trimestriel",
    "nettoyer les logs de la semaine",
    "indexer les nouveaux fichiers clients",
    "archiver les tickets fermes du mois",
]


def build_convert(rng: random.Random) -> dict:
    """Motif 1 : demande de conversion de fichier (params stables, valeurs variables)."""
    return {
        "method": "file.convert",
        "params": {
            "source": rng.choice(FICHIERS),
            "format_cible": rng.choice(FORMATS),
            "priorite": rng.choice(PRIORITES),
        },
    }


def build_status(rng: random.Random) -> dict:
    """Motif 2 : requête de statut d'une tâche."""
    return {
        "method": "task.status",
        "params": {"task_id": f"T-{rng.randint(100, 999)}"},
    }


def build_delegate(rng: random.Random) -> dict:
    """Motif 3 : délégation de tâche en langage naturel."""
    return {
        "method": "task.delegate",
        "params": {
            "task": rng.choice(TACHES),
            "assignee": rng.choice(ASSIGNEES),
            "deadline": rng.choice(DEADLINES),
        },
    }


MOTIFS = [build_convert, build_status, build_delegate]

# Bruit : JSON-RPC 2.0 valide mais méthodes uniques ou rares, params hétérogènes.
# On teste la distillation, pas la robustesse du parseur.
BRUIT = [
    lambda rng: {"method": "cache.flush", "params": {"scope": rng.choice(["global", "session"])}},
    lambda rng: {"method": "system.ping", "params": {"echo": rng.randint(1, 999)}},
    lambda rng: {"method": "config.get", "params": {"cle": rng.choice(["timeout", "locale"])}},
    lambda rng: {"method": "user.notify", "params": {"canal": "email", "sujet": "alerte disque"}},
    lambda rng: {"method": "index.rebuild", "params": {"cible": "documents", "force": True}},
    lambda rng: {"method": "quota.check", "params": {"agent": "agent_a", "periode": "7j"}},
]


def _live_client():
    """Retourne un client Anthropic, ou arrête proprement avec un message clair."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("Erreur : mode --live demandé mais ANTHROPIC_API_KEY n'est pas définie. Arrêt.",
              file=sys.stderr)
        raise SystemExit(1)
    try:
        import anthropic
    except ImportError:
        print("Erreur : paquet anthropic non installé (pip install anthropic). Arrêt.",
              file=sys.stderr)
        raise SystemExit(1)
    return anthropic.Anthropic()


def _live_rephrase(client, task: str) -> str:
    """Reformule une description de tâche via claude-haiku (mode live uniquement)."""
    response = client.messages.create(
        model=LIVE_MODEL,
        max_tokens=100,
        messages=[{"role": "user",
                   "content": f"Reformule cette consigne de tâche en une phrase courte : {task}"}],
    )
    return response.content[0].text.strip()


def generate_messages(total: int = 50, noise_ratio: float = 0.10, live: bool = False,
                      seed: int = SEED) -> list[dict]:
    """Génère le scénario : `total` requêtes JSON-RPC, 3 motifs récurrents + bruit.

    Le bruit (~noise_ratio) utilise des méthodes rares, chacune au plus une fois.
    Les ids sont attribués séquentiellement après mélange. Changer la graine
    produit un trafic aux valeurs inédites, à structure identique.
    """
    rng = random.Random(seed)
    n_bruit = round(total * noise_ratio)
    n_motifs = total - n_bruit

    messages = []
    # Répartition quasi égale des messages restants sur les 3 motifs
    for i in range(n_motifs):
        messages.append(MOTIFS[i % len(MOTIFS)](rng))
    for builder in rng.sample(BRUIT, n_bruit):
        messages.append(builder(rng))

    rng.shuffle(messages)
    for i, msg in enumerate(messages, start=1):
        msg["jsonrpc"] = "2.0"
        msg["id"] = i

    # Mode live : seules les descriptions en langage naturel passent par le LLM,
    # la structure des messages reste identique au mode mock
    if live:
        client = _live_client()
        for msg in messages:
            if msg["method"] == "task.delegate":
                msg["params"]["task"] = _live_rephrase(client, msg["params"]["task"])

    return messages
