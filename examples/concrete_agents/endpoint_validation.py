"""Origin checks only. IPv6 is not a loopback HTTP exception."""
from urllib.parse import urlsplit


def validate_endpoint(url: str, *, allow_https: bool = True,
                      allow_test_host: str | None = None) -> bool:
    """Return True only for an endpoint that is an origin.

    Endpoints must be origins: scheme, host and optional port, with no path
    other than "/". The delegation clients append "/tasks" and
    "/.well-known/agent-card.json" themselves, so a path-prefixed reverse
    proxy (for example https://host/agents/finance) is rejected by design.
    Userinfo, query, fragment, backslash, whitespace, control characters and
    port 0 are rejected. Plain HTTP is allowed only for 127.0.0.1 or
    localhost with an explicit port, or for ``allow_test_host`` without a port.
    """
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in url):
        return False
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return False
    if (not host or parsed.username is not None or parsed.password is not None
            or parsed.path not in ("", "/") or "?" in url or "#" in url
            or "\\" in url or parsed.netloc.endswith(":") or port == 0):
        return False
    if parsed.scheme == "https":
        return allow_https
    if parsed.scheme != "http":
        return False
    if host in ("127.0.0.1", "localhost"):
        return port is not None
    return host == allow_test_host and port is None and parsed.path == "/"
