"""Bounded reverse lookup of statically resolved Python calls in one Git tree."""
from collections import Counter, defaultdict
from pathlib import PurePosixPath

MAX_FILES = 20
MAX_BLOBS = 24
MAX_CALLS = 2048
MAX_PER_FILE = 256
MAX_SITES = 8


class CallerIndex:
    """Build once per side. Only the normal resolver can establish a call edge."""

    def __init__(self, files, preferred, read, resolve):
        self.sites = defaultdict(list)
        self.notes = Counter()
        self.scanned = self.calls = self.resolved = 0
        self.total = len(files)
        self.blobs = set()
        self._read = read
        folders = {PurePosixPath(path).parent for path in preferred}

        def priority(path):
            item = PurePosixPath(path)
            test = "tests" in item.parts or item.name.startswith("test_")
            return (path not in preferred, item.parent not in folders, test, path)

        ordered = sorted(files, key=priority)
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
        for name, start, end, basis in source.calls[:limit]:
            self.calls += 1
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
                ranked.append((caller_path == path, counts[caller_path], site))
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
        return dict(eligible_files=self.total, scanned_files=self.scanned,
                    calls_examined=self.calls, resolved_sites=self.resolved,
                    notes=dict(sorted(self.notes.items())))
