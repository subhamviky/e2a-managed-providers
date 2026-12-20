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
