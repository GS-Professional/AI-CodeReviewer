import argparse
import json
from pathlib import Path
from .diff import changes, revision
from .baseline import review
from .context import RepositoryContext
from .options import add_review_options, validate_strategy
from .model import HTTPModel


def main() -> int:
    parser = argparse.ArgumentParser(description="Review two immutable Git commits")
    parser.add_argument("base")
    parser.add_argument("head")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--max-requests", type=int, default=100)
    parser.add_argument("--max-output-tokens", type=int, default=2048)
    add_review_options(parser)
    parser.add_argument("--allow-send-code", action="store_true", required=True,
                        help="Explicitly authorize sending Git diff content to the configured endpoint")
    args = parser.parse_args()
    validate_strategy(parser, args)
    base, head = revision(args.repo, args.base), revision(args.repo, args.head)
    model = HTTPModel(args.endpoint, args.model, max_requests=args.max_requests,
                      max_output_tokens=args.max_output_tokens)
    context = None
    if args.strategy == "context" or args.syntax_aware:
        context = RepositoryContext(args.repo, base, head, args.max_context_chars,
                                    include_callers=args.include_callers, include_tests=args.include_tests,
                                    test_depth=args.test_depth or 1, lexical=args.lexical_context, structured=args.structured_context)
    report = review(changes(args.repo, base, head), model, args.max_chars,
                    strategy=args.strategy, context=context, syntax_aware=args.syntax_aware,
                    verify_citations=args.verify_citations)
    limits = dict(max_requests=args.max_requests, max_output_tokens=args.max_output_tokens,
                  max_chars=args.max_chars, max_context_chars=args.max_context_chars)
    print(json.dumps({"base": base, "head": head, "model": args.model, "limits": limits,
                      "usage": model.stats(), **report}, indent=2))
    return 0 if report["complete"] else 2

if __name__ == "__main__":
    raise SystemExit(main())
