"""Shared review strategy and consent rules for the CLI and benchmark."""
from .baseline import STRATEGIES


def add_review_options(parser):
    parser.add_argument("--strategy", choices=STRATEGIES, default="diff",
                        help="Review whole files, split large patches, or add repository context")
    parser.add_argument("--verify-citations", action="store_true",
                        help="Require exact changed-line quotes and check optional context citations")
    parser.add_argument("--include-callers", action="store_true",
                        help="Attach matching Python call sites with --strategy context")
    parser.add_argument("--include-tests", action="store_true",
                        help="Attach complete Python tests that call changed definitions with --strategy context")
    parser.add_argument("--test-depth", type=int, choices=(1, 2),
                        help="With --include-tests, allow direct calls (1, default) or one helper (2)")
    parser.add_argument("--syntax-aware", action="store_true",
                        help="Prefer Python definition and statement boundaries in oversized hunks")
    parser.add_argument("--max-chars", type=int, default=24000, help="Patch characters per request")
    parser.add_argument("--max-context-chars", type=int, default=6000,
                        help="Additional JSON characters for Python context (1 to 24000)")
    parser.add_argument("--structured-context", action="store_true",
                        help="Add named-function and call-shape context for JS/TS and C-family source")
    parser.add_argument("--lexical-context", action="store_true",
                        help="Add bounded source windows and literal references for non-Python files")
    parser.add_argument("--allow-send-context", action="store_true",
                        help="Authorize sending source beyond the diff, including unchanged files")


def validate_strategy(parser, args, *, offline=False):
    if args.verify_citations and getattr(args, "preflight", False):
        parser.error("--verify-citations requires review responses")
    if getattr(args, "structured_context", False) and (args.strategy != "context" or getattr(args, "preflight", False)):
        parser.error("--structured-context requires context review")
    if getattr(args, "lexical_context", False) and (args.strategy != "context" or getattr(args, "preflight", False)):
        parser.error("--lexical-context requires context review")
    if args.include_callers and (args.strategy != "context" or getattr(args, "preflight", False)):
        parser.error("--include-callers requires context review")
    if args.include_tests and (args.strategy != "context" or getattr(args, "preflight", False)):
        parser.error("--include-tests requires context review")
    if args.test_depth is not None and not args.include_tests:
        parser.error("--test-depth requires --include-tests")
    if args.syntax_aware and (args.strategy == "diff" or getattr(args, "preflight", False)):
        parser.error("--syntax-aware requires chunked or context review")
    if args.max_chars < 1 or not 1 <= args.max_context_chars <= 24000:
        parser.error("Invalid patch or context character budget")
    if args.allow_send_context and (offline or args.strategy != "context"):
        parser.error("--allow-send-context is only used with live --strategy context")
    if args.strategy == "context" and not offline and not args.allow_send_context:
        parser.error("Repository context can include unchanged code. Supply --allow-send-context to authorize it.")
