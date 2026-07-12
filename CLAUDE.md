# distilld — Contexte projet

Proxy d'observation et de distillation de protocole entre agents IA.
Invariant central : **mode shadow strict**. Le proxy relaie sans jamais
bloquer, modifier ni réécrire un message. La promotion d'un schéma ne
change que le reporting, pas le routage.

## Arborescence

```
distilld/
├── config.toml          # seuils miner/promotion, ports, chemins
├── cli.py               # point d'entrée unique (typer) : run, demo, mine,
│                        # schemas list/show, promote, demote, metrics
├── proxy/server.py      # FastAPI passthrough /a2b /b2a, log JSONL,
│                        # method_correle + validation shadow au relais
├── agents/demo_a.py     # planificateur mock (templates + graine), mode --live
├── agents/demo_b.py     # exécutant mock (serveur /rpc, réponses stables)
├── traffic/generate.py  # scénario 50 échanges : 3 motifs + ~10 % bruit
├── miner/cluster.py     # squelette structurel, clé (direction, method, squelette)
├── miner/schema_gen.py  # GenSON + raffinement enum + confiance + promotion
├── runtime/validator.py # shadow_match (jamais bloquant) + compute_metrics
├── store/schemas.json   # schémas candidats/promus (écriture atomique)
├── store/logs/          # échanges JSONL (gitignore)
└── tests/               # 4 cas : nominal, sous le seuil, bruit, garde-fou enum
```

## Workflow

```bash
cd /root/distilld
venv/bin/python cli.py demo      # orchestre agent B + proxy en sous-processus
venv/bin/python cli.py mine
venv/bin/python cli.py metrics
venv/bin/python -m pytest tests/ -v
```

- Ports : proxy 8900, agent B 8002. **8080 est pris par un service prod du VPS.**
- Les logs JSONL s'accumulent dans store/logs/ : purger avant une mesure propre.
- `demo --seed N` génère un trafic aux valeurs inédites, structure identique
  (expérience de généralisation : miner sur la graine par défaut, mesurer sur une autre).

## Pièges

- **GenSON `$schema`** : GenSON émet `"$schema": "http://json-schema.org/schema#"`,
  que jsonschema ne résout pas (DeprecationWarning, erreur à terme). La clé est
  retirée dans `infer_raw_schema()`. Ne pas la réintroduire.
- **Relais avant validation** : dans `proxy/server.py`, le relais ne dépend
  jamais du résultat de la validation shadow (échec = compté + loggé dans
  `echec_validation`, c'est tout). Invariant défensif, ne pas "simplifier".
- **`method_correle`** : les réponses JSON-RPC ne portent pas de `method` ;
  le proxy écrit ce champ sur chaque ligne de réponse au moment du relais.
  `miner/cluster.classify()` et le validator en dépendent. Pas de corrélation
  par id ailleurs.
- **Tests et seuils** : `test_sous_le_seuil` abaisse `min_occurrences` à 3 dans
  une config locale au test (3 occurrences ne généreraient rien avec la config
  par défaut) ; les seuils de promotion restent ceux de config.toml.
- **schemas.json** : écriture atomique (.tmp + os.replace) via `cli._write_schemas`.
  Un statut posé par promote/demote (`manuel: true`) est figé pour les mine suivants.

## Contraintes

- Dépendances : fastapi, uvicorn, httpx, typer, jsonschema, pydantic, genson.
  anthropic optionnel (mode --live uniquement, jamais appelé sans ANTHROPIC_API_KEY).
- Persistance JSON/JSONL uniquement. Pas de base de données, pas de dashboard.
- Commentaires en français, noms de fonctions en anglais.
- `git push` manuel (Bastien).
