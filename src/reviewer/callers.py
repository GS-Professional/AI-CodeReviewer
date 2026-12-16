"""Bounded reverse lookup of statically resolved Python calls in one Git tree."""
from collections import Counter, defaultdict
from itertools import zip_longest
from pathlib import PurePosixPath

MAX_FILES = 20
MAX_BLOBS = 24
MAX_CALLS = 2048
MAX_PER_FILE = 256
MAX_SITES = 8


def _test_file(path):
    name = PurePosixPath(path).name
    return name == "tests.py" or name.startswith("test_") or name.endswith("_test.py")


def _scan_order(files, preferred, callers, tests):
    folders = {PurePosixPath(path).parent for path in preferred}

    def priority(path):
        item = PurePosixPath(path)
        test = "tests" in item.parts or item.name.startswith("test_")
        return (path not in preferred, item.parent not in folders, test, path)

    if not tests:
        return sorted(files, key=priority)
    modules = {p.parent.name if p.stem == "__init__" else p.stem
               for p in map(PurePosixPath, preferred)}

    def test_priority(path):
        stem = PurePosixPath(path).stem.removeprefix("test_").removesuffix("_test")
        return (stem not in modules, path not in preferred, path)

    matching = sorted(filter(_test_file, files), key=test_priority)
    if not callers:
        return matching
    # Share scan limits instead of scanning the repository twice.
    ordinary = sorted((path for path in files if not _test_file(path)), key=priority)
    return [path for pair in zip_longest(matching, ordinary) for path in pair if path is not None]


def _test_priority(site):
    # Names only break ties between tests with an already resolved call.
    _, _, (owner, _, _), target, _ = site
    return owner.rpartition(".")[2] != "test_" + target.rpartition(".")[2]


class CallerIndex:
    """Build once per side. Only the normal resolver can establish a call edge."""

    def __init__(self, files, preferred, read, resolve, *, callers=True, tests=False, test_depth=1):
        self.callers = callers
        self.tests = tests
        self.indirect = test_depth == 2
        self.test_sites = defaultdict(list)
        self.indirect_sites = defaultdict(list)
        self._helper_calls = {}
        self.test_files = 0
        self.sites = defaultdict(list)
        self.notes = Counter()
        self.scanned = self.calls = self.resolved = 0
        self.blobs = set()
        self._read = read
        ordered = _scan_order(files, preferred, callers or self.indirect, tests)
        self.total = len(ordered)
        if len(ordered) > MAX_FILES:
            self.notes["file_limit"] = len(ordered) - MAX_FILES
        for path in ordered[:MAX_FILES]:
            if self.calls >= MAX_CALLS:
                self.notes["call_limit"] += 1
                break
            source, error = self.read(files[path])
            if error:
                self.notes[error] += 1
                continue
            self.scanned += 1
            self._scan(files, path, source, resolve)
        if self.indirect:
            self._link_helpers(files)
            self._helper_calls.clear()

    def read(self, oid):
        # Bound even reads performed while resolving imported symbols.
        if oid not in self.blobs and len(self.blobs) >= MAX_BLOBS:
            return None, "caller_blob_limit"
        self.blobs.add(oid)
        return self._read(oid)

    def _scan(self, files, path, source, resolve):
        cache = {}
        limit = min(MAX_PER_FILE, MAX_CALLS - self.calls)
        if len(source.calls) > limit:
            self.notes["call_limit"] += len(source.calls) - limit
        test_file = self.tests and _test_file(path)
        if test_file:
            self.test_files += 1
        bodies = dict(source.body_calls) if self.tests else {}
        for i, (name, start, end, basis) in enumerate(source.calls[:limit]):
            self.calls += 1
            if not self.callers and i not in bodies:
                continue
            key = name, basis
            if key not in cache:
                notes = set()
                cache[key] = resolve(files, path, source, name, notes, read=self.read, basis=basis)
                self.notes.update(notes)
            found = cache[key]
            if found is None:
                continue
            target_path = found.path
            target, first, last = found.symbol
            if path == target_path and first <= start <= last:
                continue  # Recursion supplies no independent usage example.
            self.resolved += 1
            key = (target_path, target, first)
            if i in bodies:
                owner = source.symbols[bodies[i]]
                evidence = dict(found.evidence, call_start=start, call_end=end)
                if test_file and owner[0].rpartition(".")[2].startswith("test_"):
                    self._retain_test(key, (path, source, owner, target, evidence))
                elif self.indirect:
                    helper = (path, owner[0], owner[1])
                    # Only the first call for each helper-target pair is needed.
                    self._helper_calls.setdefault((helper, key), (owner[2], evidence))
            if not self.callers:
                continue
            sites = self.sites[key]
            if any(p == path and s == start and e == end for p, _, s, e, _ in sites):
                continue
            if len(sites) >= MAX_SITES:
                self.notes["site_limit"] += 1
                # Prefer a new file to another example in a file already represented.
                counts = Counter(site[0] for site in sites)
                if path in counts or max(counts.values()) == 1:
                    continue
                remove = max(range(len(sites)), key=lambda i: (counts[sites[i][0]], i))
                sites.pop(remove)
            # Store references only. Code is copied into the prompt at retrieval time.
            sites.append((path, source, start, end, found.evidence))

    def _retain_test(self, key, site, *, indirect=False):
        """Keep distinct tests within one limit, reserving direct matches first."""
        direct = self.test_sites.get(key, ())
        tests = self.indirect_sites[key] if indirect else self.test_sites[key]
        if any(t[0] == site[0] and t[2] == site[2] for t in tests):
            return
        if indirect and any(t[0] == site[0] and t[2] == site[2] for t in direct):
            return
        limit = MAX_SITES - len(direct) if indirect else MAX_SITES
        tests.append(site)
        tests.sort(key=_test_priority)
        if len(tests) > limit:
            tests.pop()
            self.notes["test_limit"] += 1

    def _link_helpers(self, files):
        """Join only direct test calls with scanned helper bodies, never recursively."""
        for (helper, target), (last, inner) in self._helper_calls.items():
            path, name, first = helper
            for test_path, source, owner, _, outer in self.test_sites.get(helper, ()):
                if target == (test_path, owner[0], owner[1]):
                    continue
                via = dict(path=path, blob=files[path], symbol=name, start=first, end=last, **inner)
                evidence = dict(outer, via=via)
                self._retain_test(target, (test_path, source, owner, target[1], evidence), indirect=True)

    def lookup_tests(self, path, symbols):
        # A direct match to any changed symbol beats an indirect example.
        for index in (self.test_sites, self.indirect_sites):
            groups = [index.get((path, name, first), ()) for name, first, _ in symbols]
            for row in zip_longest(*groups):
                yield from (test for test in row if test is not None)

    def lookup(self, path, symbols):
        """Offer one site per definition before repeating a common target."""
        groups = []
        for name, first, _ in symbols:
            sites = self.sites.get((path, name, first), ())
            # Show different consumers before repeating calls from one file.
            counts = Counter()
            ranked = []
            for site in sites:
                caller_path = site[0]
                # With a test already offered, prioritize examples from production code.
                category = (caller_path == path, self.tests and _test_file(caller_path))
                ranked.append((category, counts[caller_path], site))
                counts[caller_path] += 1
            ranked.sort(key=lambda row: row[:2])
            groups.append((name, [row[2] for row in ranked]))
        for i in range(MAX_SITES):
            for target, sites in groups:
                if i < len(sites):
                    caller_path, source, start, end, evidence = sites[i]
                    owner = min((s for s in source.symbols if s[1] <= start and end <= s[2]),
                                key=lambda s: s[2] - s[1], default=("<module>", 0, 0))
                    yield caller_path, source, (owner[0], start, end), target, evidence

    def stats(self):
        result = dict(eligible_files=self.total, scanned_files=self.scanned,
                      calls_examined=self.calls, resolved_sites=self.resolved,
                      notes=dict(sorted(self.notes.items())))
        if self.tests:
            result.update(test_files_scanned=self.test_files,
                          retained_test_links=sum(map(len, self.test_sites.values())))
        if self.indirect:
            indirect = sum(map(len, self.indirect_sites.values()))
            result["retained_indirect_links"] = indirect
            result["retained_test_links"] += indirect
        return result
