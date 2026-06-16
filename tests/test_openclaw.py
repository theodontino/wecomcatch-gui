import unittest

from wecomcatch.openclaw import _find_text


class OpenClawTest(unittest.TestCase):
    def test_extracts_nested_text(self):
        self.assertEqual("summary", _find_text({"result": {"content": "summary"}}))


if __name__ == "__main__":
    unittest.main()
