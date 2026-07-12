"""Étape 6 de l'expérience : re-mine des logs live dans un store séparé
(experiment/schemas_live.json, les schémas mock ne sont pas écrasés),
diff lisible mock vs live (enums élargis, champs devenus optionnels,
nouveaux champs) et coût API de la session (somme des tokens de
live_raw.jsonl). Ne modifie ni store/schemas.json ni le miner.
"""

import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from miner.cluster import load_entries  # noqa: E402
from miner.schema_gen import mine_schemas  # noqa: E402

LOGS_LIVE = ROOT / "experiment/logs_live"
SCHEMAS_LIVE = ROOT / "experiment/schemas_live.json"


def flat_properties(schema: dict, prefix: str = "") -> dict[str, dict]:
    """Aplatit les properties d'un schéma objet en chemins pointés -> sous-schéma."""
    out = {}
    for key, sub in schema.get("properties", {}).items():
        out[prefix + key] = sub
        out.update(flat_properties(sub, prefix + key + "."))
    return out


def required_paths(schema: dict, prefix: str = "") -> set[str]:
    """Chemins pointés des champs requis, à tous les niveaux."""
    out = {prefix + key for key in schema.get("required", [])}
    for key, sub in schema.get("properties", {}).items():
        out |= required_paths(sub, prefix + key + ".")
    return out


def diff_pair(mock: dict, live: dict) -> list[str]:
    """Diff lisible entre un schéma mock et un schéma live du même couple."""
    lignes = []
    props_m, props_l = flat_properties(mock["schema"]), flat_properties(live["schema"])
    req_m, req_l = required_paths(mock["schema"]), required_paths(live["schema"])

    # Enums élargis (ou abandonnés : valeurs trop variées côté live)
    for path in sorted(props_m):
        sub_m = props_m[path]
        if "enum" not in sub_m or path not in props_l:
            continue
        sub_l = props_l[path]
        if "enum" in sub_l:
            ajouts = sorted(set(sub_l["enum"]) - set(sub_m["enum"]))
            if ajouts:
                lignes.append(f"enum élargi      {path} : {sub_m['enum']} + {ajouts}")
        else:
            lignes.append(f"enum abandonné   {path} : {sub_m['enum']} -> string libre")

    # Champs devenus optionnels (requis côté mock, présents mais non requis côté live)
    for path in sorted((req_m & set(props_l)) - req_l):
        lignes.append(f"devenu optionnel {path}")

    # Nouveaux champs (présents côté live uniquement)
    for path in sorted(set(props_l) - set(props_m)):
        suffixe = " (requis)" if path in req_l else ""
        lignes.append(f"nouveau champ    {path}{suffixe}")

    return lignes


def main() -> None:
    entries = load_entries(LOGS_LIVE)
    if not entries:
        sys.exit(f"Aucun log live dans {LOGS_LIVE}. Lancer experiment/run_live.sh.")
    with open(ROOT / "config.toml", "rb") as f:
        config = tomllib.load(f)

    store_live = mine_schemas(entries, config, {})
    SCHEMAS_LIVE.write_text(json.dumps(store_live, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")
    live = store_live["schemas"]
    with open(ROOT / "store/schemas.json", encoding="utf-8") as f:
        mock = json.load(f)["schemas"]

    print(f"Schémas live minés : {len(live)} (store séparé : experiment/schemas_live.json)")
    print("\nDiff des schémas mock vs live :")

    # Un schéma mock peut correspondre à plusieurs variantes structurelles live (-bis)
    couples_live: dict[tuple, list[str]] = {}
    for nom, entry in live.items():
        couples_live.setdefault((entry["motif"], entry["role"]), []).append(nom)

    for nom_mock in sorted(mock):
        e_mock = mock[nom_mock]
        print(f"\n{nom_mock} (mock : {e_mock['statut']}, confiance {e_mock['confiance']})")
        variantes = couples_live.get((e_mock["motif"], e_mock["role"]), [])
        if not variantes:
            print("  aucun schéma live miné pour ce couple "
                  "(structures trop éclatées ou < min_occurrences)")
            continue
        for nom_live in sorted(variantes):
            e_live = live[nom_live]
            print(f"  vs {nom_live} (live : {e_live['statut']}, "
                  f"confiance {e_live['confiance']}, "
                  f"{e_live['compteurs']['occurrences']} occ.)")
            lignes = diff_pair(e_mock, e_live)
            for ligne in lignes or ["identique (structure, enums, requis)"]:
                print(f"    {ligne}")

    couples_mock = {(entry["motif"], entry["role"]) for entry in mock.values()}
    orphelins = sorted(nom for nom, entry in live.items()
                       if (entry["motif"], entry["role"]) not in couples_mock)
    if orphelins:
        print("\nSchémas live sans équivalent mock : " + ", ".join(orphelins))

    # Coût API : somme des tokens de live_raw.jsonl
    appels = tokens_in = tokens_out = 0
    with open(LOGS_LIVE / "live_raw.jsonl", encoding="utf-8") as f:
        for line in f:
            call = json.loads(line)
            appels += 1
            tokens_in += call.get("tokens_in") or 0
            tokens_out += call.get("tokens_out") or 0
    print(f"\nCoût API de la session : {appels} appels claude-haiku, "
          f"{tokens_in} tokens in, {tokens_out} tokens out")


if __name__ == "__main__":
    main()
