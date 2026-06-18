import unittest
from datetime import datetime, timezone

from wecomcatch.time_resolver import (
    WECOM_TIMEZONE,
    is_time_label,
    resolve_time_context,
    time_label_precision,
)


class TimeResolverTest(unittest.TestCase):
    def test_uses_wecom_local_date_for_utc_reference(self):
        reference = datetime(2026, 6, 17, 16, 30, tzinfo=timezone.utc)

        resolved = resolve_time_context("上午 12:15", reference)

        self.assertEqual("2026-06-18T00:15:00+08:00", resolved.isoformat())
        self.assertEqual(WECOM_TIMEZONE, resolved.tzinfo)

    def test_maps_tuesday_labels_to_tuesday(self):
        reference = datetime(2026, 6, 18, 10, 0, tzinfo=WECOM_TIMEZONE)

        self.assertEqual(
            "2026-06-16T10:00:00+08:00",
            resolve_time_context("周二 上午 10:00", reference).isoformat(),
        )
        self.assertEqual(
            "2026-06-16T10:00:00+08:00",
            resolve_time_context("星期二 上午 10:00", reference).isoformat(),
        )

    def test_requires_the_entire_text_to_be_a_time_label(self):
        self.assertFalse(is_time_label("昨天的课程资料"))
        self.assertFalse(is_time_label("下午 12:99"))
        self.assertIsNone(resolve_time_context("2026年99月99日 上午 1:00"))

    def test_recognizes_day_precision_labels(self):
        self.assertEqual("day", time_label_precision("昨天"))
        self.assertEqual("day", time_label_precision("星期一"))
        self.assertEqual("minute", time_label_precision("下午 2:19"))


if __name__ == "__main__":
    unittest.main()
