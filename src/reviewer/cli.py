import argparse
import json
from pathlib import Path
from .diff import changes, revision
from .baseline import review
from .model import HTTPModel

def main() -> int:
    parser = argparse.ArgumentParser(description="Review two immutable Git commits")
    parser.add_argument("base")
    parser.add_argument("head")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--allow-send-code", action="store_true", required=True,
                        help="Explicitly authorize sending Git diff content to the configured endpoint")
    args = parser.parse_args()
    base, head = revision(args.repo, args.base), revision(args.repo, args.head)
    report = review(changes(args.repo, base, head), HTTPModel(args.endpoint, args.model))
    print(json.dumps({"base": base, "head": head, **report}, indent=2))
    return 0 if report["complete"] else 2

if __name__ == "__main__":
    raise SystemExit(main())
