"""Point d'entrée CLI unique de distilld."""

import json
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import httpx
import typer
import uvicorn

ROOT = Path(__file__).resolve().parent


def _schemas_path() -> Path:
    return ROOT / _load_config()["store"]["schemas_path"]


def _load_schemas() -> dict:
    """Charge store/schemas.json (candidats et promus)."""
    with open(_schemas_path(), encoding="utf-8") as f:
        return json.load(f)


def _write_schemas(store: dict) -> None:
    """Écriture atomique de schemas.json (.tmp + os.replace)."""
    path = _schemas_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _print_schema_table(schemas: dict) -> None:
    """Affiche le tableau nom / statut / confiance / compteurs."""
    if not schemas:
        print("Aucun schéma. Lancer : python cli.py mine")
        return
    print(f"{'nom':<28} {'statut':<10} {'confiance':<10} {'occ.':<6} {'valid.':<7} {'échecs':<7} manuel")
    for nom in sorted(schemas):
        entry = schemas[nom]
        compteurs = entry["compteurs"]
        print(f"{nom:<28} {entry['statut']:<10} {entry['confiance']:<10} "
              f"{compteurs['occurrences']:<6} {compteurs['validations']:<7} "
              f"{compteurs['echecs']:<7} {'oui' if entry.get('manuel') else 'non'}")


def _load_config() -> dict:
    """Charge config.toml depuis la racine du projet."""
    with open(ROOT / "config.toml", "rb") as f:
        return tomllib.load(f)


def _wait_ready(url: str, timeout_s: float = 10.0) -> None:
    """Attend qu'un serveur HTTP local accepte les connexions."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            httpx.get(url, timeout=1.0)
            return
        except httpx.TransportError:
            time.sleep(0.2)
    raise RuntimeError(f"Serveur injoignable : {url}")

app = typer.Typer(help="distilld — proxy d'observation et de distillation de protocole")


@app.callback()
def main() -> None:
    """distilld : proxy shadow entre agents IA."""


@app.command()
def run() -> None:
    """Lance le proxy shadow (passthrough JSON-RPC + logging JSONL)."""
    config = _load_config()
    uvicorn.run("proxy.server:app",
                host=config["proxy"]["host"],
                port=config["proxy"]["port"])


@app.command()
def demo(live: bool = typer.Option(False, "--live",
                                   help="Reformule les tâches via l'API Anthropic "
                                        "(exige ANTHROPIC_API_KEY)"),
         seed: int = typer.Option(None, "--seed",
                                  help="Graine du générateur (défaut : graine "
                                       "standard du scénario)")) -> None:
    """Génère le trafic synthétique à travers le proxy (agents mock par défaut)."""
    from urllib.parse import urlparse

    from agents.demo_a import SEED
    from traffic.generate import print_distribution, run_scenario

    if seed is None:
        seed = SEED

    # Mode live : clé vérifiée avant de lancer quoi que ce soit (exit 1 sinon),
    # et transmise à l'agent B via l'environnement du sous-processus
    env = os.environ.copy()
    if live:
        if not env.get("ANTHROPIC_API_KEY"):
            print("Erreur : mode --live demandé mais ANTHROPIC_API_KEY n'est pas "
                  "définie. Arrêt.", file=sys.stderr)
            raise typer.Exit(1)
        env["DISTILLD_LIVE"] = "1"

    config = _load_config()
    proxy = config["proxy"]
    agent_b = urlparse(proxy["agent_b_url"])

    # Démarre l'agent B puis le proxy en sous-processus le temps du scénario
    procs = []
    try:
        for module, host, port in [("agents.demo_b:app", agent_b.hostname, agent_b.port),
                                   ("proxy.server:app", proxy["host"], proxy["port"])]:
            procs.append(subprocess.Popen(
                [sys.executable, "-m", "uvicorn", module,
                 "--host", host, "--port", str(port), "--log-level", "warning"],
                cwd=ROOT, env=env))
            _wait_ready(f"http://{host}:{port}/")
        compteur = run_scenario(live=live, seed=seed)
        print_distribution(compteur)
    finally:
        for proc in procs:
            proc.terminate()
            proc.wait()


@app.command()
def mine() -> None:
    """Analyse les logs, génère les schémas candidats et applique la promotion."""
    from miner.cluster import load_entries
    from miner.schema_gen import mine_schemas

    config = _load_config()
    entries = load_entries(ROOT / config["store"]["logs_dir"])
    if not entries:
        print("Aucun log à analyser. Lancer d'abord : python cli.py demo")
        raise typer.Exit(1)

    store = mine_schemas(entries, config, _load_schemas().get("schemas", {}))
    _write_schemas(store)
    print(f"{len(entries)} messages analysés.\n")
    _print_schema_table(store["schemas"])


schemas_app = typer.Typer(help="Inspection des schémas candidats et promus")
app.add_typer(schemas_app, name="schemas")


@schemas_app.command("list")
def schemas_list() -> None:
    """Liste les schémas avec statut, confiance et compteurs."""
    _print_schema_table(_load_schemas().get("schemas", {}))


@schemas_app.command("show")
def schemas_show(nom: str) -> None:
    """Affiche le contenu complet d'un schéma."""
    schemas = _load_schemas().get("schemas", {})
    if nom not in schemas:
        print(f"Schéma inconnu : {nom}")
        raise typer.Exit(1)
    print(json.dumps(schemas[nom], indent=2, ensure_ascii=False))


def _set_statut(nom: str, statut: str) -> None:
    """Surcharge manuelle du statut d'un schéma (figé pour les mine suivants)."""
    store = _load_schemas()
    if nom not in store.get("schemas", {}):
        print(f"Schéma inconnu : {nom}")
        raise typer.Exit(1)
    store["schemas"][nom]["statut"] = statut
    store["schemas"][nom]["manuel"] = True
    _write_schemas(store)
    print(f"{nom} -> {statut} (surcharge manuelle)")


@app.command()
def metrics() -> None:
    """Affiche les métriques de distillation (mode shadow, schémas promus)."""
    from collections import Counter

    from miner.cluster import load_entries
    from runtime.validator import compute_metrics, index_promoted

    config = _load_config()
    entries = load_entries(ROOT / config["store"]["logs_dir"])
    if not entries:
        print("Aucun log à analyser. Lancer d'abord : python cli.py demo")
        raise typer.Exit(1)
    schemas = _load_schemas().get("schemas", {})

    m = compute_metrics(entries, index_promoted(schemas))
    statuts = Counter(entry["statut"] for entry in schemas.values())
    total, matches = m["messages_total"], m["messages_matches"]
    ech_total, ech_complets = m["echanges_total"], m["echanges_complets"]
    echecs = sum(m["echecs_par_schema"].values())

    print("Métriques distilld (mode shadow)\n")
    print(f"Messages analysés : {total} | Échanges (requête + réponse) : {ech_total}")
    print(f"Schémas : {statuts.get('promu', 0)} promus, {statuts.get('candidat', 0)} candidats\n")
    print("Taux de compilation :")
    print(f"  par message                          : {matches}/{total} ({matches / total:.1%})")
    if ech_total:
        print(f"  par échange complet (2 côtés matchés): {ech_complets}/{ech_total} "
              f"({ech_complets / ech_total:.1%})")
    print(f"\nTokens économisés (estimation longueur/4) : ~{round(m['tokens_economises'])}")
    print(f"Échecs de validation : {echecs} ({echecs / total:.1%})")
    for nom, n in sorted(m["echecs_par_schema"].items()):
        print(f"  {nom:<28} {n}")
    print("\nRépartition des matches par schéma :")
    for nom, n in sorted(m["matches_par_schema"].items()):
        print(f"  {nom:<28} {n}")


CAUSES = ["hors_enum", "champ_manquant", "mauvais_type", "json_invalide", "autre"]


def _report_stats(logs_dir: Path, promoted: dict) -> dict:
    """Statistiques d'un jeu de logs : métriques shadow + compteurs live."""
    from miner.cluster import load_entries
    from runtime.validator import compute_metrics

    # Seules les lignes du proxy portent un payload : les appels API bruts
    # de live_raw.jsonl ne sont pas des messages observés
    entries = [e for e in load_entries(logs_dir) if "payload" in e]
    if not entries:
        print(f"Aucun log dans {logs_dir}")
        raise typer.Exit(1)
    stats = compute_metrics(entries, promoted)

    # Compteurs des appels API (absents d'un jeu purement mock : zéros)
    stats["json_invalide_api"] = 0
    stats["fences_retirees"] = 0
    live_raw = logs_dir / "live_raw.jsonl"
    if live_raw.exists():
        with open(live_raw, encoding="utf-8") as f:
            for line in f:
                call = json.loads(line)
                stats["json_invalide_api"] += 0 if call.get("json_valide") else 1
                stats["fences_retirees"] += call.get("fences_retirees", 0)
    return stats


@app.command()
def report(logs_mock: Path = typer.Argument(help="Répertoire des logs mock"),
           logs_live: Path = typer.Argument(help="Répertoire des logs live")) -> None:
    """Tableau comparatif mock vs live : compilation, échecs par cause,
    champs en trop, appels json_invalide."""
    from runtime.validator import index_promoted

    promoted = index_promoted(_load_schemas().get("schemas", {}))
    cols = [("mock", _report_stats(logs_mock, promoted)),
            ("live", _report_stats(logs_live, promoted))]

    def row(label: str, values: list[str]) -> None:
        print(f"{label:<38} " + " ".join(f"{v:>16}" for v in values))

    def taux(n: int, total: int) -> str:
        return f"{n}/{total} ({n / total:.1%})" if total else "0/0"

    print("Rapport comparatif distilld (mode shadow)\n")
    row("", [nom for nom, _ in cols])
    row("Messages analysés", [str(s["messages_total"]) for _, s in cols])
    row("Échanges (requête + réponse)", [str(s["echanges_total"]) for _, s in cols])
    print("\nTaux de compilation :")
    row("  par message",
        [taux(s["messages_matches"], s["messages_total"]) for _, s in cols])
    row("  par échange complet",
        [taux(s["echanges_complets"], s["echanges_total"]) for _, s in cols])
    print("\nÉchecs de validation par cause :")
    row("  total", [str(sum(s["echecs_par_schema"].values())) for _, s in cols])
    for cause in CAUSES:
        row(f"  {cause}", [str(s["echecs_par_cause"].get(cause, 0)) for _, s in cols])
    print("\nChamps en trop (informatif, hors échec) :")
    row("  occurrences",
        [str(sum(s["champs_en_trop"].values())) for _, s in cols])
    for champ in sorted(set().union(*(s["champs_en_trop"] for _, s in cols))):
        row(f"  {champ}", [str(s["champs_en_trop"].get(champ, 0)) for _, s in cols])
    print("\nAppels API live :")
    row("  json_invalide", [str(s["json_invalide_api"]) for _, s in cols])
    row("  fences retirées", [str(s["fences_retirees"]) for _, s in cols])


@app.command()
def promote(nom: str) -> None:
    """Promeut manuellement un schéma."""
    _set_statut(nom, "promu")


@app.command()
def demote(nom: str) -> None:
    """Rétrograde manuellement un schéma au statut candidat."""
    _set_statut(nom, "candidat")


if __name__ == "__main__":
    app()
