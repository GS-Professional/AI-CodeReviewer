"""Evaluate explicit release-quality targets against adjudicated live experiments."""
import argparse
import json
from pathlib import Path

from .adjudicate import adjudicate
from .compare import _index
from .identity import fingerprint


def assess(manifest, report, judgments, development, *, independent=False,
           min_cases=10, min_repositories=3, min_known=7, min_coverage=0.9,
           min_recall=0.7, min_useful=0.7):
    """Fail closed on controls, dataset overlap, missing adjudication or weak metrics.

    This checks supplied artifacts and an explicit human attestation. It cannot
    authenticate training data, provider receipts or independence of judgments.
    Default thresholds are project targets, not statistical guarantees.
    """
    for x in (min_cases, min_repositories, min_known):
        if type(x) is not int or x < 1:
            raise ValueError("Positive integer sample targets required")
    for x in (min_coverage, min_recall, min_useful):
        if type(x) not in (int, float) or not 0 <= x <= 1:
            raise ValueError("Rate targets must be within [0,1]")
    if not development or not manifest:
        raise ValueError("Development and challenge manifests required")
    ids = [c["id"] for c in manifest]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate challenge case ID")
    indexed = _index(manifest, report)
    quality = adjudicate(manifest, report, judgments)
    known = sum(len({d["defect_id"] for d in c["expected"]}) for c in manifest)
    repos = {c["repository"] for c in manifest}
    dev_repos = {c["repository"] for m in development for c in m}
    dev_refs = {c[key] for m in development for c in m for key in ("base", "head")}
    refs = {c[key] for c in manifest for key in ("base", "head")}
    blockers = []
    if report.get("mode") != "live-model" or not isinstance(report.get("model"), str) or not report["model"].strip():
        blockers.append("live_model_required")
    requests = (report.get("usage") or {}).get("requests")
    if type(requests) is not int or requests < 1 or report.get("inference_requests") == 0:
        blockers.append("inference_usage_required")
    if repos & dev_repos or refs & dev_refs:
        blockers.append("development_overlap")
    if independent is not True:
        blockers.append("independent_adjudication_attestation_required")
    coverage = sum(row["complete"] for row in indexed.values()) / len(indexed)
    if len(manifest) < min_cases:
        blockers.append("insufficient_cases")
    if len(repos) < min_repositories:
        blockers.append("insufficient_repositories")
    if known < min_known:
        blockers.append("insufficient_known_defects")
    if coverage < min_coverage:
        blockers.append("coverage_below_target")
    if quality["known_recall"] is None or quality["known_recall"] < min_recall:
        blockers.append("recall_below_target")
    if quality["unique_useful_finding_rate"] is None or quality["unique_useful_finding_rate"] < min_useful:
        blockers.append("useful_rate_below_target")
    return dict(passed=not blockers, blockers=blockers, manifest_sha256=fingerprint(manifest),
                report_sha256=fingerprint(report), judgments_sha256=fingerprint(judgments),
                development_sha256=[fingerprint(m) for m in development],
                metrics=dict(cases=len(manifest), repositories=len(repos), known_defects=known,
                             complete_case_rate=coverage, **quality),
                targets=dict(min_cases=min_cases, min_repositories=min_repositories, min_known=min_known,
                             min_coverage=min_coverage, min_recall=min_recall, min_useful=min_useful),
                note="Artifact validation and attested adjudication only; passing is not proof of production safety or generalization.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("report", type=Path)
    p.add_argument("judgments", type=Path)
    p.add_argument("--development-manifest", type=Path, action="append", required=True)
    p.add_argument("--attest-independent-adjudication", action="store_true")
    p.add_argument("--min-cases", type=int, default=10)
    p.add_argument("--min-repositories", type=int, default=3)
    p.add_argument("--min-known", type=int, default=7)
    p.add_argument("--min-coverage", type=float, default=0.9)
    p.add_argument("--min-recall", type=float, default=0.7)
    p.add_argument("--min-useful", type=float, default=0.7)
    a = p.parse_args()
    def load(path):
        return json.loads(path.read_text(encoding="utf-8"))
    result = assess(load(a.manifest), load(a.report), load(a.judgments),
                    [load(p) for p in a.development_manifest],
                    independent=a.attest_independent_adjudication,
                    min_cases=a.min_cases, min_repositories=a.min_repositories, min_known=a.min_known,
                    min_coverage=a.min_coverage, min_recall=a.min_recall, min_useful=a.min_useful)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
