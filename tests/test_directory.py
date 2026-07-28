import json
import unittest
from unittest.mock import Mock, patch

from wecomcatch.directory import StudentTrackApiDirectoryProvider


class StudentTrackApiDirectoryProviderTest(unittest.TestCase):
    def test_reads_minimal_directory_from_authenticated_loopback_api(self):
        payload = {
            "version": "directory-v1",
            "source": "student-track-api",
            "scope": {"semesterId": "semester-1", "classId": "class-1"},
            "classes": [{"id": "class-1", "name": "一班"}],
            "semesters": [{"id": "semester-1", "name": "测试学期"}],
            "sessions": [{"id": "session-1", "code": "test-session-1"}],
            "students": [{"id": "student-1", "studentId": "S001", "name": "张三"}],
        }
        response = Mock()
        response.read.return_value = json.dumps(payload).encode("utf-8")
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)

        with patch("wecomcatch.directory.urlopen", return_value=response) as urlopen:
            snapshot = StudentTrackApiDirectoryProvider(
                "http://127.0.0.1:3000", "secret-token"
            ).snapshot("semester-1", "class-1")

        self.assertEqual(payload, snapshot)
        request = urlopen.call_args.args[0]
        self.assertEqual("Bearer secret-token", request.get_header("Authorization"))
        self.assertIn("semesterId=semester-1", request.full_url)
        self.assertIn("classId=class-1", request.full_url)

    def test_rejects_non_loopback_student_track_address(self):
        with self.assertRaisesRegex(ValueError, "loopback"):
            StudentTrackApiDirectoryProvider("https://student-track.example", "token")

    def test_rejects_loopback_userinfo_that_targets_an_external_host(self):
        with self.assertRaisesRegex(ValueError, "loopback"):
            StudentTrackApiDirectoryProvider("http://127.0.0.1:3000@evil.example", "token")

    def test_accepts_ipv6_loopback_with_an_explicit_port(self):
        provider = StudentTrackApiDirectoryProvider("http://[::1]:3000", "token")
        self.assertEqual("http://[::1]:3000", provider.base_url)

    def test_rejects_invalid_api_payload(self):
        response = Mock()
        response.read.return_value = b'{"students":[]}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch("wecomcatch.directory.urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "invalid snapshot"):
                StudentTrackApiDirectoryProvider("http://localhost:3000", "token").snapshot()


if __name__ == "__main__":
    unittest.main()
