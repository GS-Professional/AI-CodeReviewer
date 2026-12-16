"""Replay source quotes from pinned Git blobs without inference or upstream execution."""
import argparse
import json
from collections import Counter
from pathlib import Path

from reviewer.baseline import review
from reviewer.context import RepositoryContext
from reviewer.diff import changed_lines, git
from reviewer.evaluate import prepare
from reviewer.identity import fingerprint


class QuoteControl:
    """Emit synthetic records to exercise validation, never to score defects."""

    def __init__(self, repo, base, head):
        self.repo = repo
        self.refs = {"LEFT": base, "RIGHT": head}
        self.sources = {}
        self.counts = Counter()
        self.pending = None

    def line(self, side, path, number):
        key = side, path
        if key not in self.sources:
            raw = git(self.repo, "cat-file", "blob", self.refs[side] + ":" + path)
            self.sources[key] = raw.decode("utf-8").split("\n")
        return self.sources[key][number - 1].removesuffix("\r")

    def complete(self, prompt):
        if self.pending is not None:
            if "anchor_quote_mismatch" not in prompt:
                raise RuntimeError("Missing citation repair feedback")
            result, self.pending = self.pending, None
            return result
        data = json.loads(prompt.split("\n")[-1])
        path = data["path"]
        added, removed = changed_lines(data["diff"])
        records = []
        for side, numbers in (("LEFT", removed), ("RIGHT", added)):
            for number in sorted(numbers):
                quote = self.line(side, path, number)
                if quote.strip():
                    records.append(dict(path=path, line=number, side=side, quote=quote,
                                        category="testing", severity="low", message="synthetic",
                                        evidence="offline quote check"))
                    self.counts[side] += 1
        if not records:
            return "[]"
        support = []
        for index, snippet in enumerate(data.get("context", []), 1):
            for line in range(snippet["start"], snippet["end"] + 1):
                quote = self.line(snippet["side"], snippet["path"], line)
                if quote.strip():
                    support.append(dict(snippet=index, line=line, quote=quote))
                    break
            if support:
                break
        records[0]["support"] = support
        self.counts["support"] += len(support)
        self.pending = json.dumps(records)
        # Deliberately fail one quote per nonempty response, then repair on retry.
        records[0]["quote"] += " [altered]"
        self.counts["altered"] += 1
        return json.dumps(records)


def check(cases, repositories):
    totals = Counter()
    for case, _, changes in prepare(cases, repositories):
        repo = repositories / case["repository"]
        control = QuoteControl(repo, case["base"], case["head"])
        context = RepositoryContext(repo, case["base"], case["head"], include_callers=True,
                                    include_tests=True, test_depth=2)
        result = review(changes, control, max_chars=500, strategy="context", context=context,
                        syntax_aware=True, verify_citations=True)
        if not result["complete"] or control.pending is not None:
            raise RuntimeError("Incomplete citation replay for " + case["id"])
        counts = Counter(f["side"] for f in result["findings"])
        counts["support"] = sum(len(f["citations"]["support"]) for f in result["findings"])
        counts["altered"] = sum(c["citation_errors"].count("anchor_quote_mismatch")
                                for row in result["coverage"] for c in row["chunks"])
        if counts != control.counts:
            raise RuntimeError("Unexpected citation counts for " + case["id"])
        totals.update(counts)
    if not all(totals[k] for k in ("LEFT", "RIGHT", "support", "altered")):
        raise RuntimeError("Citation replay missed a required scenario")
    return dict(mode="synthetic-citations", manifest_sha256=fingerprint(cases),
                inference_requests=0, cases=len(cases),
                verified_anchors=dict(LEFT=totals["LEFT"], RIGHT=totals["RIGHT"]),
                verified_support=totals["support"], altered_responses_rejected=totals["altered"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repositories", type=Path, required=True)
    args = parser.parse_args()
    manifest = Path(__file__).resolve().parents[1] / "evaluation" / "pilot.json"
    print(json.dumps(check(json.loads(manifest.read_text(encoding="utf-8")), args.repositories), indent=2))


if __name__ == "__main__":
    main()
