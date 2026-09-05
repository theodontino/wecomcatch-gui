import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import gui_database, semantic_search, summary_service


class SemanticSearchTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.archive = root / "archive.sqlite3"
        self.gui = root / "gui.sqlite3"
        self.semantic = root / "semantic.sqlite3"
        with sqlite3.connect(self.archive) as connection:
            connection.executescript(
                """
                CREATE TABLE messages (
                    id TEXT PRIMARY KEY, conversation_id TEXT, content TEXT,
                    sender TEXT, direction TEXT, sent_at TEXT, created_at TEXT,
                    sequence_order REAL
                );
                INSERT INTO messages VALUES
                    ('m1', 'chat-1', '数学作业明天提交', '家长', 'incoming',
                     '2026-08-12T10:00:00+08:00', '2026-08-12T10:00:00+08:00', 0),
                    ('m2', 'chat-1', '老师收到会继续观察', '老师', 'outgoing',
                     '2026-08-12T10:01:00+08:00', '2026-08-12T10:01:00+08:00', 1),
                    ('m3', 'chat-2', '明天请假一天', '家长', 'incoming',
                     '2026-08-13T10:00:00+08:00', '2026-08-13T10:00:00+08:00', 0);
                """
            )
            connection.execute(
                """CREATE TABLE conversation_current_state (
                       id TEXT PRIMARY KEY, title TEXT, is_filtered INTEGER,
                       archive_status TEXT
                   )"""
            )
            connection.executemany(
                "INSERT INTO conversation_current_state VALUES (?, ?, 0, 'complete')",
                [("chat-1", "张三家长"), ("chat-2", "李四家长")],
            )
        self.patches = [
            patch.object(semantic_search, "DATABASE_PATH", self.archive),
            patch.object(semantic_search, "SEMANTIC_DATABASE_PATH", self.semantic),
            patch.object(summary_service, "DATABASE_PATH", self.archive),
            patch.object(summary_service, "GUI_DATABASE_PATH", self.gui),
            patch.object(gui_database, "GUI_DATABASE_PATH", self.gui),
        ]
        for item in self.patches:
            item.start()
        gui_database.initialize_gui_database()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        gui_database._INITIALIZED_DATABASES.discard(str(self.gui.resolve()))
        self.temp.cleanup()

    def test_fts_search_preserves_direction_and_date_filters(self):
        result = semantic_search.run_index_update()
        self.assertEqual(3, result["ftsCount"])
        found = semantic_search.search_messages(
            "数学作业", {"scope": "all", "startDate": "2026-08-12", "endDate": "2026-08-12"}
        )
        self.assertEqual(["m1", "m2"], [item["message_id"] for item in found["items"]])
        self.assertEqual("incoming", found["items"][0]["direction"])
        self.assertTrue(found["items"][1]["isContext"])

    def test_embedding_backlog_and_hybrid_retrieval_use_first_dimension(self):
        vectors = {
            "direction=incoming time=2026-08-12T10:00:00+08:00 数学作业明天提交": [1.0, 0.0],
            "direction=outgoing time=2026-08-12T10:01:00+08:00 老师收到会继续观察": [0.0, 1.0],
            "direction=incoming time=2026-08-13T10:00:00+08:00 明天请假一天": [0.5, 0.5],
        }

        def fake_embed(profile, texts):
            return [vectors.get(text, [1.0, 0.0]) for text in texts], profile["model"]

        profile = {"id": "embedding", "model": "local-key", "capability": "embedding"}
        with patch.object(semantic_search, "_embedding_request", side_effect=fake_embed):
            result = semantic_search.run_index_update(profile)
            self.assertEqual(3, result["vectorCount"])
            query = semantic_search.search_messages("数学作业", {"scope": "all"}, profile)
        self.assertEqual("m1", query["items"][0]["message_id"])
        self.assertEqual("local-key", query["indexStatus"]["embeddingModel"])

    def test_offline_fts_keeps_embedding_backlog_then_online_fills_it(self):
        offline = semantic_search.run_index_update()
        self.assertEqual(3, offline["ftsCount"])
        self.assertEqual(3, offline["pending"])
        profile = {"id": "embedding", "model": "local-key", "capability": "embedding"}
        with patch.object(
            semantic_search,
            "_embedding_request",
            return_value=([[1.0, 0.0]] * 3, "local-key"),
        ):
            online = semantic_search.run_index_update(profile)
        self.assertEqual(0, online["pending"])
        self.assertEqual(3, online["vectorCount"])

    def test_model_and_missing_dimension_mark_vectors_pending(self):
        profile_a = {"id": "embedding", "model": "model-a", "capability": "embedding"}
        with patch.object(
            semantic_search,
            "_embedding_request",
            return_value=([[1.0, 0.0]] * 3, "model-a"),
        ):
            semantic_search.run_index_update(profile_a)
        with semantic_search._connect() as connection:
            connection.execute(
                "UPDATE semantic_messages SET embedding_dim=NULL WHERE message_id='m1'"
            )
        profile_b = {"id": "embedding", "model": "model-b", "capability": "embedding"}
        calls = []

        def fake_embed(_profile, texts):
            calls.append(len(texts))
            return [[0.0, 1.0] for _ in texts], "model-b"

        with patch.object(semantic_search, "_embedding_request", side_effect=fake_embed):
            result = semantic_search.run_index_update(profile_b)
        self.assertEqual(0, result["pending"])
        self.assertEqual(3, result["vectorCount"])
        self.assertTrue(calls)

    def test_scope_filter_happens_before_top_thirty_and_empty_pool_is_empty(self):
        with sqlite3.connect(self.archive) as connection:
            connection.executemany(
                "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        f"noise-{index}",
                        "chat-1",
                        "明天噪声",
                        "家长",
                        "incoming",
                        "2026-08-12T10:10:00+08:00",
                        "2026-08-12T10:10:00+08:00",
                        index + 2,
                    )
                    for index in range(35)
                ],
            )
        semantic_search.run_index_update()
        with patch.object(semantic_search, "_eligible_ids", return_value={"m3"}):
            scoped = semantic_search.search_messages("明天", {"scope": "feedback_only"})
        self.assertEqual(["m3"], [item["message_id"] for item in scoped["items"]])
        with patch.object(semantic_search, "_eligible_ids", return_value=set()):
            empty = semantic_search.search_messages("明天", {"scope": "feedback_only"})
        self.assertEqual([], empty["items"])

    def test_fts_miss_falls_back_to_scoped_content_search(self):
        semantic_search.run_index_update()
        with semantic_search._connect() as connection:
            semantic_search._prepare_candidate_rowids(
                connection,
                "all",
                "",
                "",
                "",
                {"m3"},
                None,
            )
            connection.execute("DELETE FROM messages_fts WHERE message_id='m3'")
            found = semantic_search._fts_candidates(connection, "明天请")

        self.assertEqual(["m3"], [item["message_id"] for item in found])

    def test_embedding_check_only_discovers_and_loads_existing_loopback_model(self):
        profile = {
            "id": "embedding",
            "model": "Qwen/Qwen3-Embedding-0.6B-GGUF",
            "capability": "embedding",
            "baseUrl": "http://127.0.0.1:1234/v1",
            "managementBaseUrl": "http://127.0.0.1:1234",
            "autoLoad": True,
        }
        with patch.object(
            semantic_search,
            "_http_json",
            side_effect=[
                {"models": [{"key": profile["model"], "type": "embedding"}]},
                {"type": "embedding", "status": "loaded"},
            ],
        ) as request:
            result = semantic_search.check_embedding_model(profile)
        self.assertEqual("loaded", result["status"])
        self.assertEqual(profile["model"], result["modelKey"])
        self.assertEqual("POST", request.call_args_list[1].kwargs["method"])
        self.assertIn("/api/v1/models/load", request.call_args_list[1].args[0])

    def test_embedding_management_address_cannot_leave_loopback(self):
        profile = {
            "model": "embedding",
            "capability": "embedding",
            "managementBaseUrl": "https://example.test",
        }
        result = semantic_search.check_embedding_model(profile)
        self.assertEqual("error", result["status"])
        self.assertEqual("embedding update failed", result["lastError"])

    def test_filtered_conversations_never_enter_index(self):
        with sqlite3.connect(self.archive) as connection:
            connection.execute(
                "UPDATE conversation_current_state SET is_filtered=1 WHERE id='chat-2'"
            )
        semantic_search.run_index_update()
        result = semantic_search.search_messages("请假", {"scope": "all"})
        self.assertEqual([], result["items"])

    def test_newly_filtered_conversation_is_removed_at_query_time(self):
        semantic_search.run_index_update()
        with sqlite3.connect(self.archive) as connection:
            connection.execute(
                "UPDATE conversation_current_state SET is_filtered=1 WHERE id='chat-2'"
            )
        result = semantic_search.search_messages("请假", {"scope": "all"})
        self.assertEqual([], result["items"])

    def test_query_model_must_match_index_model(self):
        profile_a = {"id": "a", "model": "model-a", "capability": "embedding"}
        with patch.object(
            semantic_search,
            "_embedding_request",
            return_value=([[1.0, 0.0]] * 3, "model-a"),
        ):
            semantic_search.run_index_update(profile_a)
        profile_b = {"id": "b", "model": "model-b", "capability": "embedding"}
        with patch.object(
            semantic_search,
            "_embedding_request",
            return_value=([[0.0, 1.0]], "model-b"),
        ):
            result = semantic_search.search_messages("没有词法命中", {"scope": "all"}, profile_b)
        self.assertEqual([], result["items"])
        self.assertIsNotNone(result["semanticError"])


if __name__ == "__main__":
    unittest.main()
