"""Build deterministic, executable development cases with paired clean controls."""
import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .diff import changes
from .identity import fingerprint


@dataclass(frozen=True)
class Fixture:
    name: str
    path: str
    base: str
    clean: str
    buggy: str
    oracle: str
    anchor: str
    side: str = "RIGHT"
    extra: tuple = ()


# All code and oracles below are authored fixtures, not downloaded projects.
FIXTURES = (
    Fixture("page-boundary", "paging.py",
            "def page(items, offset, size):\n    return items[offset:offset + size]\n",
            "def page(items, offset, size):\n    end = offset + size\n    return items[offset:end]\n",
            "def page(items, offset, size):\n    end = offset + size - 1\n    return items[offset:end]\n",
            "from paging import page\nassert page([1, 2, 3, 4], 1, 2) == [2, 3]\nassert page([1], 0, 0) == []\n",
            "    end = offset + size - 1"),
    Fixture("cache-scope", "cache.py",
            "class Cache:\n    def __init__(self):\n        self.data = {}\n\n    def put(self, namespace, key, value):\n        self.data[(namespace, key)] = value\n\n    def get(self, namespace, key):\n        return self.data[(namespace, key)]\n",
            "class Cache:\n    def __init__(self):\n        self.data = {}\n\n    def put(self, namespace, key, value):\n        pair = (namespace, key)\n        self.data[pair] = value\n\n    def get(self, namespace, key):\n        pair = (namespace, key)\n        return self.data[pair]\n",
            "class Cache:\n    def __init__(self):\n        self.data = {}\n\n    def put(self, namespace, key, value):\n        self.data[key] = value\n\n    def get(self, namespace, key):\n        return self.data[key]\n",
            "from cache import Cache\nc = Cache()\nc.put('a', 'k', 1)\nc.put('b', 'k', 2)\nassert c.get('a', 'k') == 1\nassert c.get('b', 'k') == 2\n",
            "        self.data[key] = value"),
    Fixture("empty-average", "stats.py",
            "def average(values):\n    if not values:\n        return 0\n    return sum(values) / len(values)\n",
            "def average(values):\n    if not values:\n        return 0\n    count = len(values)\n    return sum(values) / count\n",
            "def average(values):\n    return sum(values) / (len(values) or 1) if values else None\n",
            "from stats import average\nassert average([]) == 0\nassert average([2, 4]) == 3\n",
            "        return 0", "LEFT"),
    Fixture("mutable-default", "labels.py",
            "def add_label(label, labels=None):\n    labels = [] if labels is None else labels\n    labels.append(label)\n    return labels\n",
            "def add_label(label, labels=None):\n    if labels is None:\n        labels = []\n    labels.append(label)\n    return labels\n",
            "def add_label(label, labels=[]):\n    labels.append(label)\n    return labels\n",
            "from labels import add_label\nassert add_label('a') == ['a']\nassert add_label('b') == ['b']\n",
            "def add_label(label, labels=[]):"),
    Fixture("cross-file-units", "convert.py",
            "def milliseconds(seconds):\n    return seconds * 1000\n",
            "def milliseconds(seconds):\n    scale = 1000\n    return seconds * scale\n",
            "def milliseconds(seconds):\n    return seconds * 100\n",
            "from schedule import delay\nassert delay(2) == 2000\nassert delay(0) == 0\n",
            "    return seconds * 100", extra=(("schedule.py", "from convert import milliseconds\n\ndef delay(seconds):\n    return milliseconds(seconds)\n"),)),
    Fixture("interval-end", "ranges.py",
            "def contains(start, stop, value):\n    return start <= value < stop\n",
            "def contains(start, stop, value):\n    return value >= start and value < stop\n",
            "def contains(start, stop, value):\n    return start <= value <= stop\n",
            "from ranges import contains\nassert contains(0, 3, 0)\nassert not contains(0, 3, 3)\nassert not contains(2, 2, 2)\n",
            "    return start <= value <= stop"),
    Fixture("inheritance-contract", "storage.py",
            "class Store:\n    def read(self, key):\n        return key.strip()\n",
            "class Store:\n    def read(self, key):\n        normalized = key.strip()\n        return normalized\n",
            "class Store:\n    def read(self, key):\n        return key.strip().lower()\n",
            "from client import PrefixStore\nassert PrefixStore().read(' ABC ') == 'prefix:ABC'\n",
            "        return key.strip().lower()", extra=(("client.py", "from storage import Store\n\nclass PrefixStore(Store):\n    def read(self, key):\n        return 'prefix:' + super().read(key)\n"),)),
    Fixture("copy-isolation", "records.py",
            "def with_status(record, status):\n    result = dict(record)\n    result['status'] = status\n    return result\n",
            "def with_status(record, status):\n    result = record.copy()\n    result['status'] = status\n    return result\n",
            "def with_status(record, status):\n    result = record\n    result['status'] = status\n    return result\n",
            "from records import with_status\nr = {'status': 'old'}\nassert with_status(r, 'new') == {'status': 'new'}\nassert r == {'status': 'old'}\n",
            "    result = record"),
)


def _git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_AUTHOR_NAME="Benchmark", GIT_AUTHOR_EMAIL="benchmark@example.invalid",
               GIT_COMMITTER_NAME="Benchmark", GIT_COMMITTER_EMAIL="benchmark@example.invalid",
               GIT_AUTHOR_DATE="2001-01-01T00:00:00Z", GIT_COMMITTER_DATE="2001-01-01T00:00:00Z")
    return subprocess.run(["git", "-C", str(repo), "-c", "core.autocrlf=false",
                           "-c", "commit.gpgsign=false", *args], env=env, check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30).stdout.decode().strip()


def _commit(repo, message):
    _git(repo, "add", "--all")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _write(path, source):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(source.encode("utf-8"))


def _oracle(repo, source):
    # This executes only fixed authored fixtures in freshly created repositories.
    # Isolation flags avoid user site packages; this is not a security sandbox.
    wrapper = ("import sys\nsys.path.insert(0, '.')\ntry:\n"
               "    exec(compile(sys.stdin.read(), '<oracle>', 'exec'), {})\n"
               "except AssertionError:\n    sys.exit(42)\n")
    return subprocess.run([sys.executable, "-I", "-B", "-c", wrapper], cwd=repo,
                          input=source, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=10).returncode


def build(root):
    """Create fresh Git histories; fail unless each regression oracle behaves as expected."""
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=False)
    repos = root / "repos"
    repos.mkdir()
    cases, evidence = [], []
    for f in FIXTURES:
        repo = repos / f.name
        repo.mkdir()
        _git(repo, "init", "--object-format=sha1", "--initial-branch=base", "--template=")
        for name, code in f.extra:
            _write(repo / name, code)
        _write(repo / f.path, f.base)
        base = _commit(repo, "Base")
        if _oracle(repo, f.oracle) != 0:
            raise RuntimeError("Base oracle failed: " + f.name)
        for kind, source, expected_exit in (("clean", f.clean, 0), ("buggy", f.buggy, 42)):
            _git(repo, "checkout", "-b", kind, base)
            _write(repo / f.path, source)
            head = _commit(repo, "Change")
            exit_code = _oracle(repo, f.oracle)
            if exit_code != expected_exit:
                raise RuntimeError("Unexpected oracle result: " + f.name + "/" + kind)
            diff = changes(repo, base, head)
            if len(diff) != 1 or not diff[0].reviewable or diff[0].path != f.path:
                raise RuntimeError("Unexpected fixture patch: " + f.name)
            expected = []
            if kind == "buggy":
                original = f.base if f.side == "LEFT" else f.buggy
                numbers = [i for i, line in enumerate(original.splitlines(), 1) if line == f.anchor]
                anchors = diff[0].deleted_lines if f.side == "LEFT" else diff[0].added_lines
                if len(numbers) != 1 or numbers[0] not in anchors:
                    raise RuntimeError("Invalid fixture anchor: " + f.name)
                expected = [dict(path=f.path, side=f.side, line=numbers[0], defect_id=f.name)]
            ident = f.name + "-" + kind
            cases.append(dict(id=ident, repository=f.name, base=base, head=head, expected=expected,
                              pair=f.name, kind=kind))
            evidence.append(dict(id=ident, oracle_sha256=fingerprint(f.oracle), base_exit=0, head_exit=exit_code))
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps(cases, indent=2) + "\n", encoding="utf-8")
    result = dict(mode="authored-development-fixtures", cases=len(cases), pairs=len(FIXTURES),
                  manifest_sha256=fingerprint(cases), oracle_checks=len(FIXTURES) + len(cases), evidence=evidence)
    (root / "oracle-results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory; must not exist")
    args = parser.parse_args()
    print(json.dumps(build(args.output), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
