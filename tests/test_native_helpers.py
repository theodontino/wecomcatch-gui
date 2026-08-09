import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import accessibility, drafting, navigation
from wecomcatch.native_helpers import HELPER_DIRECTORY_ENV, packaged_native_helper


class PackagedNativeHelpersTest(unittest.TestCase):
    def test_source_checkout_without_helper_directory_keeps_development_fallback(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(packaged_native_helper("axnavigate"))

    def test_packaged_helper_directory_is_mandatory_when_configured(self):
        with tempfile.TemporaryDirectory() as temporary:
            with (
                patch.dict(os.environ, {HELPER_DIRECTORY_ENV: temporary}, clear=False),
                patch("wecomcatch.accessibility.subprocess.run") as run,
            ):
                with self.assertRaisesRegex(RuntimeError, "missing or not executable"):
                    accessibility.build_native_tool()
                run.assert_not_called()

    def test_all_accessibility_bridges_use_prebuilt_executables(self):
        with tempfile.TemporaryDirectory() as temporary:
            helper_root = Path(temporary)
            for name in (
                "axdraft",
                "axdump",
                "axnavigate",
                "axscrollmessages",
                "axvisiblemessages",
            ):
                path = helper_root / name
                path.write_text("synthetic helper", encoding="utf-8")
                path.chmod(0o755)

            with (
                patch.dict(
                    os.environ,
                    {HELPER_DIRECTORY_ENV: str(helper_root)},
                    clear=False,
                ),
                patch("wecomcatch.accessibility.subprocess.run") as accessibility_run,
                patch("wecomcatch.navigation.subprocess.run") as navigation_run,
                patch("wecomcatch.drafting.subprocess.run") as drafting_run,
            ):
                self.assertEqual(
                    (helper_root / "axdump").resolve(),
                    accessibility.build_native_tool(),
                )
                self.assertEqual(
                    (helper_root / "axnavigate").resolve(),
                    navigation.build_navigation_tool(),
                )
                self.assertEqual(
                    (helper_root / "axscrollmessages").resolve(),
                    navigation._build_native(
                        navigation.SCROLL_SOURCE,
                        navigation.SCROLL_BINARY,
                        "message scroll",
                    ),
                )
                self.assertEqual(
                    (helper_root / "axvisiblemessages").resolve(),
                    navigation._build_native(
                        navigation.VISIBLE_SOURCE,
                        navigation.VISIBLE_BINARY,
                        "visible message",
                    ),
                )
                self.assertEqual(
                    (helper_root / "axdraft").resolve(),
                    drafting.build_draft_tool(),
                )

            accessibility_run.assert_not_called()
            navigation_run.assert_not_called()
            drafting_run.assert_not_called()

    def test_unknown_helper_name_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "unknown native helper"):
            packaged_native_helper("unexpected-helper")


if __name__ == "__main__":
    unittest.main()
