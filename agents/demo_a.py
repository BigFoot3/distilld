"""Agent A synthétique (planificateur).

Mode mock par défaut : génère des requêtes JSON-RPC 2.0 valides
("method" string + "params" objet) à partir de templates déterministes
avec variables aléatoires. Aucune clé API requise.

Mode live optionnel : les params des 3 motifs sont rédigés par
claude-haiku via l'API Anthropic (l'enveloppe JSON-RPC reste construite
par le code, le bruit reste mock). Exige ANTHROPIC_API_KEY et le paquet
anthropic (extra [live]) ; sinon erreur claire et arrêt propre.
Aucune réparation des sorties LLM : JSON non parsable = params
{"_raw": sortie} relayé tel quel, les échecs SONT la mesure.
"""

import json
import os
import random
import re
import sys
import time
import tomllib
from pathlib import Path

# Racine du projet (parent de agents/)
ROOT = Path(__file__).resolve().parent.parent

# Graine fixe : le scénario mock est reproductible d'une exécution à l'autre
SEED = 42

# Modèle utilisé uniquement en mode live
LIVE_MODEL = "claude-haiku-4-5"

# Seule normalisation de transport autorisée : retrait déterministe des fences
# markdown (``` ou ```json) en tête/fin de sortie, une seule regex. Dans un
# système d'agents réel la validité syntaxique est garantie par le framework ;
# les fences sont un artefact du harnais de démo. Valeurs et structure ne sont
# jamais touchées.
FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL)

# Prompts live de l'agent A : scénario métier en français, champs attendus
# nommés UNE fois, aucun exemple de valeur (Haiku choisit librement)
PROMPTS_A = {
    "file.convert": (
        "Tu es un agent planificateur. Formule une demande de conversion de "
        "fichier : un document source, un format cible, une priorité. Réponds "
        "uniquement avec l'objet JSON des paramètres, contenant les champs "
        "source, format_cible et priorite. Aucun texte autour, pas de backticks."
    ),
    "task.status": (
        "Tu es un agent planificateur. Demande le statut d'une tâche en cours "
        "en fournissant son identifiant. Réponds uniquement avec l'objet JSON "
        "des paramètres, contenant le champ task_id. Aucun texte autour, pas "
        "de backticks."
    ),
    "task.delegate": (
        "Tu es un agent planificateur. Délègue une tâche bureautique à un "
        "collaborateur : la description de la tâche, la personne assignée, une "
        "échéance. Réponds uniquement avec l'objet JSON des paramètres, "
        "contenant les champs task, assignee et deadline. Aucun texte autour, "
        "pas de backticks."
    ),
}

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


def _live_raw_path() -> Path:
    """Chemin du log brut des appels live (sert aussi de compteur budget)."""
    with open(ROOT / "config.toml", "rb") as f:
        config = tomllib.load(f)
    return ROOT / config["store"]["logs_dir"] / "live_raw.jsonl"


def _max_live_calls() -> int:
    with open(ROOT / "config.toml", "rb") as f:
        return tomllib.load(f)["live"]["max_live_calls"]


def _budget_used() -> int:
    """Appels live déjà consommés = lignes de live_raw.jsonl (partagé A/B)."""
    path = _live_raw_path()
    if not path.exists():
        return 0
    with open(path, encoding="utf-8") as f:
        return sum(1 for _ in f)


def live_params(client, agent: str, motif: str, prompt: str) -> tuple[object, bool]:
    """Appelle claude-haiku pour rédiger un objet params/result, logge l'appel brut.

    Retourne (params, json_valide). Sortie non parsable = ({"_raw": sortie},
    False), sans retry ni correction : ces échecs font partie de la mesure.
    """
    response = client.messages.create(
        model=LIVE_MODEL,
        max_tokens=300,
        messages=[{"role": "user", "content": prompt}],
    )
    sortie = response.content[0].text
    # Normalisation de transport (fences markdown) : voir FENCE_RE. La sortie
    # loggée reste brute ; ce qui ne parse pas après retrait = json_invalide.
    fence = FENCE_RE.match(sortie)
    texte = fence.group(1) if fence else sortie
    try:
        params = json.loads(texte)
        json_valide = True
    except json.JSONDecodeError:
        params = {"_raw": sortie}
        json_valide = False

    line = {
        "ts": time.time(),
        "agent": agent,
        "motif": motif,
        "prompt": prompt,
        "sortie": sortie,
        "tokens_in": getattr(response.usage, "input_tokens", None),
        "tokens_out": getattr(response.usage, "output_tokens", None),
        "json_valide": json_valide,
        "fences_retirees": 1 if fence else 0,
    }
    path = _live_raw_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")
    return params, json_valide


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

    # Mode live : les params des 3 motifs sont rédigés par Haiku (le bruit
    # reste mock, l'enveloppe JSON-RPC reste construite par le code)
    if live:
        client = _live_client()
        max_calls = _max_live_calls()
        n_live = sum(1 for msg in messages if msg["method"] in PROMPTS_A)
        # Chaque échange motif coûte 2 appels (requête A + réponse B)
        if _budget_used() + 2 * n_live > max_calls:
            print(f"Erreur : budget live insuffisant ({_budget_used()} appels déjà "
                  f"consommés + {2 * n_live} nécessaires > max_live_calls="
                  f"{max_calls}). Arrêt.", file=sys.stderr)
            raise SystemExit(1)
        n_invalide = 0
        for msg in messages:
            if msg["method"] not in PROMPTS_A:
                continue
            if _budget_used() >= max_calls:
                print(f"Erreur : max_live_calls={max_calls} atteint. Arrêt.",
                      file=sys.stderr)
                raise SystemExit(1)
            msg["params"], json_valide = live_params(
                client, "agent_a", msg["method"], PROMPTS_A[msg["method"]])
            if not json_valide:
                n_invalide += 1
        print(f"Agent A live : {n_live} appels Haiku, json_invalide : {n_invalide}")

    return messages
