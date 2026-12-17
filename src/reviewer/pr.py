"""Review an open GitHub pull request from a trusted local clone; never publish."""
import argparse
import json
import os
from pathlib import Path

from .diff import git, revision
from .github import GitHub, _pr_refs
from .model import HTTPModel
from .options import add_review_options, validate_strategy
from .panel import run_panel, DEFAULT_ROLES
from .explore import MAX_ROUNDS


def review_pr(repo, api, repository, number, model, **options):
    """Resolve the live PR snapshot, review its unique merge base, and recheck refs.

    No checkout, fetch or execution of PR code. Missing objects fail closed.
    Output can be passed directly to the explicit preview/publish command.
    """
    base_tip, head = _pr_refs(api.pr(), repository, number, allow_draft=True)
    if revision(repo, base_tip) != base_tip or revision(repo, head) != head:
        raise ValueError("PR commits missing from trusted local clone")
    bases = git(repo, "merge-base", "--all", base_tip, head).decode().splitlines()
    if len(bases) != 1:
        raise ValueError("PR requires unique merge base")
    report = run_panel(repo, bases[0], head, model, **options)
    if _pr_refs(api.pr(), repository, number, allow_draft=True) != (base_tip, head):
        raise ValueError("PR changed during review; rerun with new objects")
    report["pull_request"] = dict(repository=repository.lower(), number=number,
                                  base_tip=base_tip, head=head)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("repository")
    p.add_argument("number", type=int)
    p.add_argument("--repo", type=Path, default=Path("."))
    p.add_argument("--endpoint", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--roles", nargs="+", choices=DEFAULT_ROLES, default=DEFAULT_ROLES)
    p.add_argument("--max-requests", type=int, default=100)
    p.add_argument("--max-output-tokens", type=int, default=2048)
    p.add_argument("--max-investigations", type=int, default=32)
    p.add_argument("--explore-rounds", type=int, choices=range(MAX_ROUNDS + 1), default=0)
    add_review_options(p)
    p.set_defaults(strategy="context", verify_citations=True)
    p.add_argument("--allow-send-code", action="store_true", required=True)
    a = p.parse_args()
    validate_strategy(p, a)
    if a.explore_rounds and a.strategy != "context":
        p.error("Exploration requires context strategy")
    try:
        api = GitHub(a.repository, a.number, os.environ.get("GITHUB_TOKEN"))
        model = HTTPModel(a.endpoint, a.model, max_requests=a.max_requests, max_output_tokens=a.max_output_tokens)
        report = review_pr(a.repo, api, a.repository, a.number, model, roles=a.roles,
                           strategy=a.strategy, max_chars=a.max_chars, max_context_chars=a.max_context_chars,
                           syntax_aware=a.syntax_aware, include_callers=a.include_callers, include_tests=a.include_tests,
                           test_depth=a.test_depth or 1, max_requests=a.max_requests, max_output_tokens=a.max_output_tokens,
                           max_investigations=a.max_investigations, lexical_context=a.lexical_context,
                           explore_rounds=a.explore_rounds, structured_context=a.structured_context)
        print(json.dumps(dict(model=a.model, **report), indent=2))
        return 0 if report["complete"] else 2
    except Exception as exc:
        p.exit(2, f"PR review failed: {type(exc).__name__}\n")


if __name__ == "__main__":
    raise SystemExit(main())
