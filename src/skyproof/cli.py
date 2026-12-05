"""Command line entry point. Only `check-sie` and `scenarios` work today."""

from __future__ import annotations

import argparse
from pathlib import Path

from .scenarios import load_scenarios
from .sie_client import load_models, make_client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="skyproof")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-sie", help="call SIE once to confirm credentials and the embed/rerank models")
    sc = sub.add_parser("scenarios", help="list the fault scenarios")
    sc.add_argument("--file", type=Path, default=Path("scenarios/failsafe_matrix.yaml"))
    args = parser.parse_args(argv)

    if args.cmd == "scenarios":
        for s in load_scenarios(args.file):
            print(f"{s.id:28} {s.flight_mode:10} {s.failure['component']}:{s.failure['type']}  {s.description}")
        return 0

    if args.cmd == "check-sie":
        from sie_sdk.types import Item

        models = load_models()
        client = make_client()
        vec = client.encode(models.embed, Item(text="RC link lost in position mode"))
        print(f"embed {models.embed}: dense dim {len(vec['dense'])}")
        scored = client.score(
            models.rerank,
            Item(text="what happens when the RC link is lost?"),
            [Item(id="a", text="RC loss failsafe action"), Item(id="b", text="battery low threshold")],
        )
        print(f"rerank {models.rerank}: {scored['scores']}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
