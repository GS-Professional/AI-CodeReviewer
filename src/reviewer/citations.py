"""Check source quotes against only the patch and snippets in one model request."""
import hashlib

from .diff import iter_changed_lines
from .identity import fingerprint

MAX_SUPPORT = 3


class CitationError(ValueError):
    """Only fixed error codes may be surfaced in reports and retry prompts."""


def instructions(has_context):
    text = (
        "Each finding must explicitly include side and a string field named quote. "
        "Copy the full nonblank source line at that side and line exactly, including whitespace. "
        "Omit the first diff marker (+ or -) and line ending. Keep evidence as an explanation.\n"
    )
    if has_context:
        text += (
            f"Optionally add support, an array of at most {MAX_SUPPORT} distinct context citations. "
            "Each has exactly snippet (1-based index in context), line (absolute file line number), "
            "and quote (full nonblank source line, including whitespace, without the line ending).\n"
        )
    return text


def unique_fields(pairs):
    """Reject ambiguous JSON objects before accepting either value of a duplicate."""
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise CitationError("duplicate_field")
    return obj


def _check(quote, source, code):
    if source is None or not isinstance(quote, str) or not quote.strip() or quote != source:
        raise CitationError(code)
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


class CitationVerifier:
    def __init__(self, change, snippets):
        self.patch_sha256 = fingerprint(change.patch)
        self.anchors = {(side, line): text for side, line, text in iter_changed_lines(change.patch)}
        self.snippets = [(s, s["code"].split("\n")) for s in snippets]

    def verify(self, finding, quote, support):
        anchor = self.anchors.get((finding.side, finding.line))
        digest = _check(quote, anchor, "anchor_quote_mismatch")
        if not isinstance(support, list) or len(support) > MAX_SUPPORT:
            raise CitationError("invalid_support")
        verified, seen = [], set()
        for item in support:
            if not isinstance(item, dict) or set(item) != {"snippet", "line", "quote"}:
                raise CitationError("invalid_support")
            index, line = item["snippet"], item["line"]
            if type(index) is not int or not 1 <= index <= len(self.snippets) or type(line) is not int:
                raise CitationError("invalid_support_location")
            snippet, lines = self.snippets[index - 1]
            offset = line - snippet["start"]
            if not 0 <= offset < len(lines) or line > snippet["end"]:
                raise CitationError("invalid_support_location")
            # Two overlapping snippets may expose the same source line.
            key = snippet["side"], snippet["path"], line
            if key in seen:
                raise CitationError("duplicate_support")
            seen.add(key)
            line_hash = _check(item["quote"], lines[offset].removesuffix("\r"), "support_quote_mismatch")
            verified.append(dict(snippet=index, line=line, line_sha256=line_hash,
                                 path=snippet["path"], side=snippet["side"], role=snippet["role"],
                                 symbol=snippet["symbol"], blob=snippet["blob"]))
        return dict(patch_sha256=self.patch_sha256, line_sha256=digest, support=verified)
