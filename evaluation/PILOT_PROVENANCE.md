# Historical pilot (development only)

These two cases are hand-inspected from public GitHub commit patches. They have not been checked out or executed locally. They are not a representative test set or independently adjudicated.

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

## Reproduce

Clone the public repository into repos/itsdangerous (full history; do not run upstream code). Run the preflight command in README. The manifest pins both base/head pairs. The future fix and this provenance file must never be passed into the reviewer. Both cases are development data, not held-out data. The use of one project and a documentation-only control prevents general conclusions. Expand to manually verified bug introductions and clean executable code across multiple repositories before publishing quality metrics.
