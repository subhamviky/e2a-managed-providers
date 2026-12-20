import os
import unittest
from unittest.mock import patch
from examples.concrete_agents.a2a_sdk_specialist import configured_loopback_port


class A2AServerPortTests(unittest.TestCase):
    def test_default_port(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(configured_loopback_port(), 8766)

    def test_valid_custom_port(self):
        with patch.dict(os.environ, {"CONCRETE_A2A_PORT": "8767"}):
            self.assertEqual(configured_loopback_port(), 8767)

    def test_invalid_ports(self):
        for value in ("0", "-1", "65536", "not-a-port", "1.5", ""):
            with self.subTest(value=value):
                with patch.dict(os.environ, {"CONCRETE_A2A_PORT": value}):
                    with self.assertRaisesRegex(ValueError, "CONCRETE_A2A_PORT"):
                        configured_loopback_port()


if __name__ == "__main__":
    unittest.main()
