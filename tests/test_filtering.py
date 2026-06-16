import unittest

from wecomcatch.filtering import annotate_candidates, conversation_filter


class ConversationFilterTest(unittest.TestCase):
    def setUp(self):
        self.config = {
            "conversation_filter": {
                "enabled": True,
                "include_title_patterns": [],
                "exclude_title_patterns": ["^(每日新闻|系统消息)$"],
                "exclude_subtitle_patterns": ["自动推送"],
            }
        }

    def test_excludes_matching_title(self):
        result = conversation_filter({"title": "每日新闻", "subtitle": "今日内容"}, self.config)

        self.assertTrue(result["excluded"])
        self.assertEqual("title_pattern", result["reason"])

    def test_excludes_matching_subtitle(self):
        result = conversation_filter({"title": "工作通知", "subtitle": "自动推送"}, self.config)

        self.assertTrue(result["excluded"])
        self.assertEqual("subtitle_pattern", result["reason"])

    def test_annotates_normal_conversation_as_included(self):
        candidates = annotate_candidates([{"title": "项目群", "subtitle": "方案确认"}], self.config)

        self.assertFalse(candidates[0]["archive_filter"]["excluded"])


if __name__ == "__main__":
    unittest.main()
