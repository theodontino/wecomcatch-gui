import unittest

from wecomcatch.history import _capture


class HistoryCaptureTest(unittest.TestCase):
    def test_module_imports(self):
        self.assertTrue(callable(_capture))


if __name__ == "__main__":
    unittest.main()
