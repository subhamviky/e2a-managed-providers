import re
import unittest
from pathlib import Path

from examples.concrete_agents.endpoint_validation import validate_endpoint
from examples.concrete_agents.tenants import is_allowed_tenant


class OriginTests(unittest.TestCase):
    def test_origins(self):
        for url in ("http://127.0.0.1:8765", "http://localhost:8765", "https://example.com"):
            self.assertTrue(validate_endpoint(url), url)
        self.assertFalse(validate_endpoint("https://example.com", allow_https=False))
        self.assertFalse(validate_endpoint("http://agent.test/"))
        self.assertTrue(validate_endpoint("http://agent.test/", allow_test_host="agent.test"))

    def test_tenant_source(self):
        self.assertFalse(is_allowed_tenant([]))
        pattern = re.compile(r"""['"]alpha['"]\s*,\s*['"]beta['"]""")
        for path in Path(__file__).parent.rglob("*.py"):
            if path.name != "tenants.py" and not path.name.startswith("test_"):
                self.assertNotRegex(path.read_text(), pattern, str(path))


class RejectedEndpointFormTests(unittest.TestCase):
    """Each rejected form is checked directly, without running the HTTP client."""

    def test_rejected_forms(self):
        rejected = (
            "https://user:pw@example.com",      # userinfo
            "https://user@example.com",         # userinfo without password
            "https://example.com?x=1",          # query
            "https://example.com/?x=1",         # query after root path
            "https://example.com#frag",         # fragment
            "http://127.0.0.1:0",               # port 0
            "https://example.com:0",            # port 0 over HTTPS
            "http://localhost",                 # loopback without port
            "http://[::1]:80",                  # IPv6 loopback is not an exception
            "http://127.0.0.1.evil.example:80", # loopback-looking hostname
            " https://example.com",             # leading space
            "https://example.com ",             # trailing space
            "https://exa\tmple.com",            # tab
            "https://example.com\t",            # trailing tab
            "https://example.com/agents/finance",  # path: endpoints must be origins
        )
        for url in rejected:
            with self.subTest(url=url):
                self.assertFalse(validate_endpoint(url))
