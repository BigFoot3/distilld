"""Point d'entrée CLI unique de distilld."""

import subprocess
import sys
import time
import tomllib
from pathlib import Path

import httpx
import typer
import uvicorn

ROOT = Path(__file__).resolve().parent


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
                                        "(exige ANTHROPIC_API_KEY)")) -> None:
    """Génère le trafic synthétique à travers le proxy (agents mock par défaut)."""
    from urllib.parse import urlparse

    from traffic.generate import print_distribution, run_scenario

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
                cwd=ROOT))
            _wait_ready(f"http://{host}:{port}/")
        compteur = run_scenario(live=live)
        print_distribution(compteur)
    finally:
        for proc in procs:
            proc.terminate()
            proc.wait()


if __name__ == "__main__":
    app()
