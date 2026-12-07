# Historical pilot (development only)

These five cases are hand-inspected from public GitHub commit patches. They have not been checked out or executed locally. They are not a representative test set or independently adjudicated.

## itsdangerous-py3-compression
- Upstream: https://github.com/pallets/itsdangerous
- Change: https://github.com/pallets/itsdangerous/commit/819d6d31bafcc72729554565b4c0d5a213e2085f
- Later correction: https://github.com/pallets/itsdangerous/commit/13963243459dbcd6b84c78eef533d392878dfde8
- Label: compression-marker, correctness, RIGHT itsdangerous.py:679.
- Rationale: the Python 3 compatibility change converts payload to bytes and then compares the integer obtained by indexing bytes to a one-byte bytes object. The compression marker is not recognized under Python 3. The later correction checks the prefix instead.
- Scope: label the faulty changed predicate, not the entire compatibility migration; earlier Python 3 support may already have been broken. This is a historical defective changed line, not proof that the commit first introduced all symptoms. Other findings in this large commit may be legitimate.

## itsdangerous-doc-link-control
- Change: https://github.com/pallets/itsdangerous/commit/f8f1b8c9620db963bc286b2281c6c0fb8a4bddb7
- One README link typo correction, no executable code changed. No expected introduced defect. This is a narrow documentation negative control, not a clean executable-code benchmark.

## itsdangerous-default-salt-assignment
- Change: https://github.com/pallets/itsdangerous/commit/c609bd4d5ef2d224a72f5cc17d50578efbe29e9d
- Later correction: https://github.com/pallets/itsdangerous/commit/8ce5ea36aea7096849eaa892bfc87b7f35087c12
- Label: missing-assignment, RIGHT itsdangerous.py:592.
- Rationale: the introduced method contains an identity comparison where the default value needs to be assigned. The later fix replaces the comparison with assignment. The introduced line and later correction were both inspected.
- Scope: a genuine newly added defective statement. Other defects in the same change may remain unlabeled.

## click-local-variable-rename-control
- Change: https://github.com/pallets/click/commit/634549fc180a4c7655eafedce5b84a9b140b0a35
- The entire single-file patch was inspected. It consistently renames a local variable in four methods, without changing control flow or expressions other than the name. No expected introduced defect. This is a manually inspected executable-code control, not a formal proof of behavioral equivalence or an independently executed regression test.

## markupsafe-striptags-whitespace
- Change: https://github.com/pallets/markupsafe/commit/a24df39e1bb01c1ca69363a97520719d2d307793 (first parent comparison).
- Later correction: https://github.com/pallets/markupsafe/commit/60a6512315d0ce05e6788808f80be526f2084b3f
- Label: whitespace-normalized-too-early, RIGHT src/markupsafe/__init__.py:162.
- Rationale: collapsing whitespace before removing tags can leave consecutive spaces in the resulting text, such as when a tag separates two spaces. The later fix moves whitespace collapsing after tag removal and adds a regression test. Both patches inspected; upstream tests have not been executed.
- Scope: known functional regression; other issues may remain unlabeled.

## Reproduce
Clone full public histories into repos/itsdangerous, repos/click and repos/markupsafe (no checkout required; do not run upstream code). Run preflight as described in README. CI also performs this check. Never pass future fixes or this provenance file to the reviewer. All cases are development data, not held-out data. These five cases from three repositories are far too few for general conclusions; the dataset is not independently adjudicated.
