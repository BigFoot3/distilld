# distilld

Optic pour les agents IA.

distilld observe le trafic JSON-RPC entre deux agents, détecte les motifs récurrents et mesure quelle part des échanges pourrait passer en messages typés déterministes au lieu de prose LLM.

## Concept

Deux agents s'échangent des tâches en langage naturel via JSON-RPC. Le proxy distilld s'intercale entre eux en mode shadow : il relaie chaque message tel quel et le journalise en JSONL. Il ne bloque rien, ne réécrit rien. La promotion d'un schéma change le reporting, pas le routage.

Le miner lit les logs, normalise chaque message en squelette structurel (clés triées, valeurs remplacées par leur type JSON) et regroupe par clé (direction, method, squelette). Chaque cluster d'au moins `min_occurrences` messages produit un JSON Schema candidat, inféré par GenSON puis raffiné : un champ string devient un enum des valeurs observées quand il compte au plus `enum_max_values` valeurs distinctes et un ratio distinctes/occurrences sous `enum_ratio_max`. Les champs numériques gardent un type simple, sans bornes inférées.

Un candidat passe au statut promu quand il valide au moins `min_validations` messages historiques avec un taux de succès d'au moins `seuil_confiance`. Les trois seuils vivent dans `config.toml`. Un motif complet associe deux schémas promus : requête et réponse.

Le validator confronte ensuite chaque message aux schémas promus et remplit `schema_match` au fil de l'eau. Il compte les échecs de validation dans le champ `echec_validation` sans jamais toucher au relais.

## Flux

```
agent A ──requête──────> proxy ──────────────────> agent B
agent A <─réponse─────── proxy <────────────────── agent B
                           │ (log JSONL, method_correle,
                           │  validation shadow)
                           ▼
                   store/logs/*.jsonl
                           │  python cli.py mine
                           ▼
              clusters ──> GenSON ──> raffinement enum
                           │
                           ▼
                  store/schemas.json
              (candidat ──> promu par seuil)
                           │  python cli.py metrics
                           ▼
        taux de compilation, tokens économisés, échecs
```

## Installation

```bash
python3 -m venv venv
venv/bin/pip install fastapi uvicorn httpx typer jsonschema pydantic genson
```

Mode live optionnel : `venv/bin/pip install anthropic` et exporter `ANTHROPIC_API_KEY`. Sans la clé, `demo --live` refuse de démarrer avec un message clair. Le mode mock par défaut n'appelle aucune API.

## Commandes

| Commande | Effet |
|----------|-------|
| `python cli.py run` | Lance le proxy seul |
| `python cli.py demo [--seed N] [--live]` | Démarre agent B + proxy et joue 50 échanges à travers le proxy |
| `python cli.py mine` | Clustering, génération des schémas, promotion automatique |
| `python cli.py schemas list` | Tableau des schémas : statut, confiance, compteurs |
| `python cli.py schemas show <nom>` | Contenu complet d'un schéma |
| `python cli.py promote <nom>` / `demote <nom>` | Surcharge manuelle du statut, figée pour les mine suivants |
| `python cli.py metrics` | Métriques de distillation sur les logs |

## Résultats

Trafic de démo : 50 échanges (100 messages), 3 motifs récurrents de 15 requêtes chacun, 5 messages de bruit à méthode rare.

| Mesure | Valeur |
|--------|--------|
| Schémas promus | 6 (3 motifs x requête/réponse), confiance 1.0 |
| Taux de compilation par message | 90/100 (90 %) |
| Taux par échange complet (2 côtés matchés) | 45/50 (90 %) |
| Tokens économisés (estimation) | ~2560 |
| Échecs de validation | 0 |
| Bruit | 0 match, 0 schéma généré |

### Expérience de généralisation

Schémas minés sur le trafic de la graine par défaut, puis mesurés sur un trafic de graine 1337, jamais vu du miner : 90/100 par message, 45/50 par échange complet, 0 échec de validation. Les enums couvraient déjà l'ensemble des valeurs des templates. Sur du trafic réel, une valeur inédite dans un champ enum ferait chuter ce taux (voir limites).

## Limites connues

- La corrélation requête/réponse repose sur le proxy seul, qui écrit `method_correle` au moment du relais. Une réponse observée par un autre chemin reste inclassable.
- Les enums figent les valeurs vues pendant le mining. Une valeur légitime mais inédite (`priorite: "urgente"`) compte comme échec de validation tant qu'un nouveau `mine` n'a pas élargi le schéma.
- L'estimation de tokens (longueur du payload / 4) reste grossière : elle ignore la tokenisation réelle et ce que les agents économiseraient en contexte.
