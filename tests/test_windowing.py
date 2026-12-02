import unittest
from unittest.mock import patch

from wecomcatch.windowing import normalize_wecom_window, restore_wecom_window


class WindowNormalizationTest(unittest.TestCase):
    def setUp(self):
        self.config = {
            "application_names": ["WeCom"],
            "window_normalization": {
                "enabled": True,
                "width": 1200,
                "height": 800,
                "restore_after_task": True,
            },
        }

    def test_normalizes_and_restores_changed_window(self):
        normalized = {
            "current_size": {"width": 1200, "height": 800},
        }
        restored = {
            "current_size": {"width": 1000, "height": 700},
        }
        with (
            patch(
                "wecomcatch.windowing.get_wecom_window_size",
                return_value={
                    "width": 1000,
                    "height": 700,
                },
            ),
            patch(
                "wecomcatch.windowing.set_wecom_window_size", side_effect=[normalized, restored]
            ) as set_size,
        ):
            state = normalize_wecom_window(self.config)
            restore_wecom_window(state, self.config)

        self.assertTrue(state["changed"])
        self.assertEqual(2, set_size.call_count)
        self.assertEqual((1200.0, 800.0, ["WeCom"]), set_size.call_args_list[0].args)
        self.assertEqual((1000.0, 700.0, ["WeCom"]), set_size.call_args_list[1].args)

    def test_does_not_set_window_when_size_already_matches(self):
        with (
            patch(
                "wecomcatch.windowing.get_wecom_window_size",
                return_value={
                    "width": 1200,
                    "height": 800,
                },
            ),
            patch("wecomcatch.windowing.set_wecom_window_size") as set_size,
        ):
            state = normalize_wecom_window(self.config)
            restore_wecom_window(state, self.config)

        self.assertFalse(state["changed"])
        set_size.assert_not_called()

    def test_restores_original_size_when_normalization_verification_fails(self):
        constrained = {
            "current_size": {"width": 1100, "height": 700},
        }
        restored = {
            "current_size": {"width": 1000, "height": 700},
        }
        with (
            patch(
                "wecomcatch.windowing.get_wecom_window_size",
                return_value={
                    "width": 1000,
                    "height": 700,
                },
            ),
            patch(
                "wecomcatch.windowing.set_wecom_window_size", side_effect=[constrained, restored]
            ) as set_size,
        ):
            with self.assertRaisesRegex(RuntimeError, "did not reach"):
                normalize_wecom_window(self.config)

        self.assertEqual(2, set_size.call_count)
        self.assertEqual((1000.0, 700.0, ["WeCom"]), set_size.call_args_list[1].args)

    def test_brings_wecom_to_front_when_window_initially_hidden(self):
        normalized = {"current_size": {"width": 1200, "height": 800}}
        with (
            patch(
                "wecomcatch.windowing.get_wecom_window_size",
                side_effect=[RuntimeError("no window"), {"width": 1000, "height": 700}],
            ),
            patch("wecomcatch.windowing.bring_wecom_to_front", return_value=True) as wakeup,
            patch("wecomcatch.windowing.time.sleep"),
            patch("wecomcatch.windowing.set_wecom_window_size", return_value=normalized),
        ):
            state = normalize_wecom_window(self.config)

        wakeup.assert_called_once_with(["WeCom"])
        self.assertTrue(state["changed"])


if __name__ == "__main__":
    unittest.main()
