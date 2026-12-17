"""Fetch pinned public Git objects only; no checkout or execution of upstream code."""
import argparse
import json
import re
import subprocess
from pathlib import Path

REMOTES = {
    "jinja": "https://github.com/pallets/jinja.git",
    "requests": "https://github.com/psf/requests.git",
    "werkzeug": "https://github.com/pallets/werkzeug.git",
}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("destination", type=Path, help="New directory for isolated repositories")
    p.add_argument("--ca-file", type=Path, help="Optional trusted CA certificate bundle")
    args = p.parse_args()
    cases = json.loads((Path(__file__).resolve().parents[1] / "evaluation/challenge.json").read_text())
    pins = {name: set() for name in REMOTES}
    for case in cases:
        for field in ("base", "head"):
            sha = case[field]
            if not re.fullmatch(r"[0-9a-f]{40}", sha):
                raise ValueError("Invalid pin")
            pins[case["repository"]].add(sha)
    args.destination.mkdir(parents=True, exist_ok=False)
    command = ["git"]
    if args.ca_file:
        command.extend(["-c", f"http.sslCAInfo={args.ca_file.resolve()}"])
    for name, hashes in pins.items():
        repo = args.destination / name
        subprocess.run(command + ["init", str(repo)], check=True, timeout=30)
        subprocess.run(command + ["-C", str(repo), "fetch", "--no-tags", "--depth=1",
                                  REMOTES[name], *sorted(hashes)], check=True, timeout=300)
        for sha in hashes:
            subprocess.run(command + ["-C", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"],
                           check=True, timeout=30)
    print("Pinned challenge objects fetched; run reviewer.evaluate to preflight and evaluate.")


if __name__ == "__main__":
    main()
