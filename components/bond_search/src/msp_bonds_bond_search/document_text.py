"""Bounded text inspection of explicitly supplied bytes, without network I/O.

Internal helper only. Source routing is not document authentication. A hash
binds the received bytes, not their truth, authorship or currentness.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
from urllib.parse import urlsplit

from .research_routes import build_research_routes, validate_reported_route

MAX_BYTES = 2_000_000
MAX_TEXT_CHARS = 500_000
MAX_BLOCKS = 10_000
MAX_EXCERPT = 4_000


@dataclass(frozen=True)
class TextBlock:
    index: int
    locator: str
    text: str = field(repr=False)


@dataclass(frozen=True)
class TextCapture:
    subject: str
    policy_fingerprint: str
    check_code: str
    source: str
    document_url: str = field(repr=False)
    artifact_sha256: str
    artifact_bytes: int
    media_type: str
    retrieved_at: datetime
    document_date: date | None
    status: str
    extraction_method: str
    blocks: tuple[TextBlock, ...] = field(repr=False)


def _safe_host(url):
    if not isinstance(url, str) or not url or len(url) > 2000 or any(
        ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url
    ):
        raise ValueError("INVALID_DOCUMENT_URL")
    try:
        p = urlsplit(url)
        if (p.scheme != "https" or not p.hostname or p.username or p.password
                or p.port is not None or p.fragment):
            raise ValueError("INVALID_DOCUMENT_URL")
        return p.hostname.lower().removeprefix("www.")
    except ValueError:
        raise ValueError("INVALID_DOCUMENT_URL") from None


class _Blocks:
    def __init__(self):
        self.rows = []
        self.total = 0

    def add(self, text, locator):
        if not text.strip():
            return
        self.total += len(text)
        if self.total > MAX_TEXT_CHARS or len(self.rows) >= MAX_BLOCKS:
            raise ValueError("EXTRACTION_LIMIT_EXCEEDED")
        self.rows.append(TextBlock(len(self.rows), locator, text))


class _HtmlNodes(HTMLParser):
    # This is not a browser. CSS, visibility and table layout are not evaluated.
    _SKIP = {"head", "script", "style", "template", "noscript", "iframe"}

    def __init__(self, blocks):
        super().__init__(convert_charrefs=True)
        self.blocks = blocks
        self.ignored = []

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self.ignored.append(tag)
            if len(self.ignored) > 128:
                raise ValueError("HTML_NESTING_LIMIT_EXCEEDED")

    def handle_endtag(self, tag):
        if self.ignored and self.ignored[-1] == tag:
            self.ignored.pop()

    def handle_startendtag(self, tag, attrs):
        # Self-closing ignored elements contain no text.
        pass

    def handle_data(self, data):
        if not self.ignored:
            line, col = self.getpos()
            self.blocks.add(data, f"html-source-line:{line}:column:{col + 1}")


def capture_document_text(snapshot, plan, *, check_code, source, document_url,
                          artifact_bytes, media_type, retrieved_at,
                          document_date=None, now=None):
    """Inspect UTF-8 plain text or HTML supplied by an authorized caller.

    The trusted plan and snapshot must be built server-side. No URLs are
    opened. Neither a routed source nor the requested subject verifies the
    actual contents of the artifact. No fact is marked confirmed.
    """
    clock = datetime.now(timezone.utc) if now is None else now
    if not isinstance(clock, datetime) or clock.utcoffset() is None:
        raise ValueError("INVALID_CLOCK")
    if (not isinstance(retrieved_at, datetime) or retrieved_at.utcoffset() is None
            or retrieved_at > clock):
        raise ValueError("INVALID_RETRIEVAL_TIME")
    if document_date is not None and (
        type(document_date) is not date or document_date > retrieved_at.date()
    ):
        raise ValueError("INVALID_DOCUMENT_DATE")
    if not isinstance(artifact_bytes, bytes) or not 0 < len(artifact_bytes) <= MAX_BYTES:
        raise ValueError("INVALID_ARTIFACT_SIZE_OR_TYPE")
    if media_type not in ("text/plain", "text/html"):
        raise ValueError("UNSUPPORTED_MEDIA_TYPE")
    subject = plan.get("isin")
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 80:
        raise ValueError("INVALID_SUBJECT")
    routing = build_research_routes(snapshot, plan)
    validate_reported_route(routing, fingerprint=snapshot.fingerprint,
                            code=check_code, source=source)
    registered = snapshot.resource(source)
    if _safe_host(document_url) != _safe_host(registered.url):
        raise ValueError("DOCUMENT_HOST_MISMATCH")
    try:
        text = artifact_bytes.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        raise ValueError("UNSUPPORTED_TEXT_ENCODING") from None
    if "\x00" in text:
        raise ValueError("INVALID_TEXT_CONTENT")
    blocks = _Blocks()
    if media_type == "text/plain":
        for i, line in enumerate(text.splitlines(), 1):
            blocks.add(line, f"text-line:{i}")
        method = "UTF8_TEXT_LINES"
    else:
        parser = _HtmlNodes(blocks)
        parser.feed(text)
        parser.close()
        if parser.ignored:
            raise ValueError("HTML_UNCLOSED_IGNORED_ELEMENT")
        method = "HTML_TEXT_NODES_NOT_RENDERED"
    return TextCapture(
        subject, snapshot.fingerprint, check_code, source, document_url,
        sha256(artifact_bytes).hexdigest(), len(artifact_bytes), media_type,
        retrieved_at.astimezone(timezone.utc), document_date,
        "TEXT_EXTRACTED_REVIEW_REQUIRED" if blocks.rows else "NO_TEXT_REVIEW_REQUIRED",
        method, tuple(blocks.rows),
    )


def document_excerpt(capture, *, block_index, start, end):
    """Select exact character offsets from an extracted block; end exclusive.

    Only trusted in-memory captures are accepted by the future integration.
    Extracted offsets are not raw byte offsets or PDF coordinates.
    """
    if not isinstance(capture, TextCapture):
        raise ValueError("INVALID_CAPTURE")
    if type(block_index) is not int or not 0 <= block_index < len(capture.blocks):
        raise ValueError("INVALID_BLOCK_INDEX")
    block = capture.blocks[block_index]
    if (type(start) is not int or type(end) is not int
            or not 0 <= start < end <= len(block.text) or end - start > MAX_EXCERPT):
        raise ValueError("INVALID_EXCERPT_RANGE")
    excerpt = block.text[start:end]
    if not excerpt.strip():
        raise ValueError("EMPTY_EXCERPT")
    return {
        "status": "EXCERPT_UNVERIFIED", "subject": capture.subject,
        "policy_fingerprint": capture.policy_fingerprint,
        "check_code": capture.check_code, "source": capture.source,
        "document_url": capture.document_url, "artifact_sha256": capture.artifact_sha256,
        "extraction_method": capture.extraction_method,
        "retrieved_at": capture.retrieved_at.isoformat(),
        "document_date": capture.document_date.isoformat() if capture.document_date else None,
        "locator": block.locator, "block_index": block_index,
        "start": start, "end_exclusive": end, "text": excerpt,
        "excerpt_sha256": sha256(excerpt.encode("utf-8")).hexdigest(),
        "verified": False,
    }
