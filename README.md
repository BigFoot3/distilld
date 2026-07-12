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
| `python cli.py report <logs_mock> <logs_live>` | Tableau comparatif entre deux jeux de logs : compilation, échecs par cause, champs en trop |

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

## Expérience live (mock vs claude-haiku)

Les schémas distillés sur trafic mock tiennent-ils face à du trafic rédigé par un LLM ? Protocole rejouable : `experiment/run_live.sh`. Baseline mock (graine 42, 6 schémas promus), puis 50 échanges dont les params de requête (agent A) et de réponse (agent B) sont rédigés par claude-haiku, validation shadow au fil de l'eau contre les schémas mock, report comparatif, re-mine des logs live dans un store séparé (`experiment/schemas_live.json`). Les pièces du protocole vivent dans `experiment/` : logs mock de référence, logs live, appels API bruts.

### Résultat : la structure généralise, les valeurs divergent

Quand Haiku produit du JSON parsable, il respecte le jeu de champs demandé : zéro champ manquant, zéro champ en trop sur 100 messages. Les échecs viennent des valeurs. 75 % des échecs sont des hors-enum : `"succès"` là où le mock disait `"done"`, des prénoms là où le mock alignait `worker-1..3`, des dates libres hors de l'enum `deadline`. Le miner avait figé en enum des valeurs que seul le déterminisme du mock rendait stables.

| Mesure | mock | live |
|--------|------|------|
| Compilation par message | 90/100 (90 %) | 30/100 (30 %) |
| Compilation par échange complet | 45/50 (90 %) | 0/50 (0 %) |
| Échecs hors_enum | 0 | 45 |
| Échecs champ_manquant | 0 | 0 |
| Échecs mauvais_type | 0 | 1 |
| Échecs json_invalide | 0 | 14 |
| Champs en trop (informatif) | 0 | 0 |
| Fences markdown retirées | 0 | 26 |

Le 0/50 par échange découle de l'arithmétique : les deux schémas requête qui passent à 15/15 s'apparient chacun à une réponse qui échoue. Coût réel de la session : 90 appels claude-haiku, 8 565 tokens in, 4 003 tokens out, soit ~0,03 $.

### Protocole : normalisation de transport

Une seule normalisation s'applique aux sorties LLM : le retrait des fences markdown en tête et fin de sortie, par une regex unique (26 retraits sur 90 appels). Dans un système d'agents réel, la validité syntaxique du JSON est garantie par la sérialisation ou le tool calling du framework, pas par le LLM ; les fences sont un artefact du harnais de démo. La variabilité mesurée vit dans les valeurs et la structure, qui ne sont jamais touchées. Aucun retry, aucune correction de clés, de valeurs ou de structure : ce qui ne parse pas après retrait des fences part tel quel en `{"_raw": ...}` et compte en json_invalide.

### Réserves

- Les 14 json_invalide se concentrent sur `task.status.reponse` (12/15) : artefact probable du prompt de harnais de ce motif. Chiffre à lire avec cette réserve.
- Cas dégénéré : le re-mine des logs live a produit un schéma `task.status.reponse` dont le champ requis est `_raw`, le marqueur d'échec de parsing. Le miner a appris l'erreur de transport. Enseignement : un miner de production doit exclure les erreurs de transport du corpus avant clustering.

### Piste (non implémentée)

Enums évolutifs : relâchement contrôlé d'un champ enum vers string libre après N valeurs inédites observées, au lieu du couperet actuel entre enum figé et échec de validation.

## Limites connues

- La corrélation requête/réponse repose sur le proxy seul, qui écrit `method_correle` au moment du relais. Une réponse observée par un autre chemin reste inclassable.
- Les enums figent les valeurs vues pendant le mining. Une valeur légitime mais inédite (`priorite: "urgente"`) compte comme échec de validation tant qu'un nouveau `mine` n'a pas élargi le schéma.
- L'estimation de tokens (longueur du payload / 4) reste grossière : elle ignore la tokenisation réelle et ce que les agents économiseraient en contexte.
