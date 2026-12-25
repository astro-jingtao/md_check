"""URL backend: httpx HEAD-then-GET reachability checks with result cache.

Network checking is the one reference job a library does better than hand
rolled sockets: httpx owns redirects, TLS, and timeouts. Results cache in
the md-check cache directory for a day so repeated runs do not re-fetch.
"""

from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
import time
from urllib.parse import urlsplit

import httpx

from md_check.config import effective_reference
from md_check.document.model import Document, iter_links
from md_check.document.scan import Link
from md_check.finding import Finding, Severity
from md_check.providers.base import CheckContext

RULE_URL_UNREACHABLE = "reference.url-unreachable"

#: How long a cached URL verdict stays fresh (seconds).
CACHE_TTL_S = 24 * 3600


def check_documents(docs: list[Document], context: CheckContext) -> list[Finding]:
    """Check every http/https link in all documents for reachability.

    Documents run under their effective reference settings (global overlaid
    by matching per-file sections): a document whose ``url_unreachable`` rule
    is off contributes nothing, and documents with different timeouts,
    method lists, or bare-URL states are checked in their own group with
    its own client.
    """
    groups: dict[tuple[int, tuple[str, ...], bool], list[Document]] = {}
    for doc in docs:
        check = effective_reference(context.config, str(doc.path)).url_unreachable
        if not check.enabled:
            continue
        key = (check.timeout_ms, tuple(check.methods), check.bare_urls)
        groups.setdefault(key, []).append(doc)
    findings: list[Finding] = []
    for (timeout_ms, methods, bare_urls), group in groups.items():
        findings.extend(_check_group(group, context, timeout_ms, list(methods), bare_urls))
    return findings


def _check_group(
    docs: list[Document],
    context: CheckContext,
    timeout_ms: int,
    methods: list[str],
    bare_urls: bool,
) -> list[Finding]:
    """Check the http/https links of one settings group for reachability;
    ``bare_urls`` decides whether a bare URL in prose is one of them."""
    occurrences: dict[str, list[tuple[Document, Link]]] = {}
    for doc in docs:
        for link in _iter_urls(doc, bare_urls):
            occurrences.setdefault(link.href, []).append((doc, link))
    if not occurrences:
        return []

    cache_path = context.cache_root / "url-cache.json"
    cache = _load_cache(cache_path)
    now = time.time()
    findings: list[Finding] = []
    dirty = False
    with httpx.Client(timeout=timeout_ms / 1000, follow_redirects=True) as client:
        for url, places in occurrences.items():
            entry = cache.get(url)
            if isinstance(entry, dict) and now - entry.get("checked", 0) < CACHE_TTL_S:
                verdict = entry
            else:
                verdict = _check_url(url, client, methods)
                cache[url] = {**verdict, "checked": now}
                dirty = True
            if not verdict.get("ok"):
                for doc, link in places:
                    findings.append(
                        Finding(
                            file=str(doc.path),
                            line=link.line,
                            col=link.col,
                            severity=Severity.WARN,
                            rule=RULE_URL_UNREACHABLE,
                            message=f"URL {verdict.get('reason') or 'unreachable'}: {url}",
                        )
                    )
    if dirty:
        _save_cache(cache_path, cache)
    return findings


def _iter_urls(doc: Document, bare_urls: bool) -> Iterator[Link]:
    """Yield the http/https links of one document: the written syntax
    always, a bare URL in prose under ``bare_urls``."""
    for link in iter_links(doc):
        if link.bare and not bare_urls:
            continue
        if urlsplit(link.href).scheme in ("http", "https"):
            yield link


def _check_url(url: str, client: httpx.Client, methods: list[str]) -> dict:
    """One URL through the given methods; one retry on transport errors.

    A definitive HTTP failure (every method answered >= 400) is returned
    without retry — it is a verdict, not a hiccup. Transport errors are
    retried once after half a second.

    Returns
    -------
    dict
        ``{"ok": bool, "status": int | None, "reason": str | None}``.
    """
    for attempt in range(2):
        try:
            status: int | None = None
            for method in methods:
                response = client.request(method, url)
                status = response.status_code
                if status < 400:
                    return {"ok": True, "status": status, "reason": None}
                if method == "head" and status in (404, 405, 501):
                    continue  # HEAD-blind server; the next method answers
            verdict = {
                "ok": False,
                "status": status,
                "reason": f"unreachable (HTTP {status})",
            }
        except httpx.HTTPError as err:
            if attempt == 1:
                return {
                    "ok": False,
                    "status": None,
                    "reason": f"check failed ({type(err).__name__})",
                }
            time.sleep(0.5)
            continue
        return verdict
    return {"ok": False, "status": None, "reason": "check failed"}


def _load_cache(cache_path: Path) -> dict:
    """Read the URL cache, tolerating absence and corruption."""
    try:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_cache(cache_path: Path, cache: dict) -> None:
    """Write the URL cache, creating the parent directory when needed."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")
