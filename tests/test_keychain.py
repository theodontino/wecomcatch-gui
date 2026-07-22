import unittest
from subprocess import CompletedProcess
from unittest.mock import patch

from wecomcatch.keychain import ModelKeychain


class ModelKeychainTest(unittest.TestCase):
    def test_saves_secret_only_through_security_tool(self):
        with patch("wecomcatch.keychain.subprocess.run", return_value=CompletedProcess([], 0, "", "")) as run:
            ModelKeychain().save("test-secret")
        command = run.call_args.args[0]
        self.assertEqual("/usr/bin/security", command[0])
        self.assertIn("test-secret", command)


if __name__ == "__main__":
    unittest.main()
