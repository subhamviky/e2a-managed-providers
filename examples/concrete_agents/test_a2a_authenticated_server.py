import os
import unittest
from unittest.mock import patch
from examples.concrete_agents.a2a_authenticated_server import authenticated_app_from_environment


class AuthenticatedLauncherTests(unittest.TestCase):
    def test_missing_authentication_configuration_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "requires JWT"):
                authenticated_app_from_environment()

    def test_partial_authentication_configuration_fails_closed(self):
        with patch.dict(os.environ, {"CONCRETE_A2A_JWT_PUBLIC_KEY": "public",
                                     "CONCRETE_A2A_JWT_ISSUER": "issuer"}, clear=True):
            with self.assertRaises(ValueError):
                authenticated_app_from_environment()

    def test_symmetric_key_rejected(self):
        with patch.dict(os.environ, {"CONCRETE_A2A_JWT_PUBLIC_KEY": "shared-secret",
                                     "CONCRETE_A2A_JWT_ISSUER": "issuer",
                                     "CONCRETE_A2A_JWT_AUDIENCE": "audience"}, clear=True):
            with self.assertRaisesRegex(ValueError, "asymmetric PEM"):
                authenticated_app_from_environment()


if __name__ == "__main__":
    unittest.main()
