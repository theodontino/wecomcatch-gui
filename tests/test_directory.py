import sqlite3
import tempfile
import unittest
from pathlib import Path

from wecomcatch.directory import StudentTrackSQLiteProvider


class StudentTrackSQLiteProviderTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "student-track.db"
        connection = sqlite3.connect(self.path)
        connection.executescript(
            '''
            CREATE TABLE "Class" (id TEXT PRIMARY KEY, code TEXT, name TEXT);
            CREATE TABLE "Student" (id TEXT PRIMARY KEY, name TEXT, studentId TEXT, classId TEXT, gender TEXT);
            CREATE TABLE "Semester" (id TEXT PRIMARY KEY, name TEXT, startDate TEXT, endDate TEXT);
            CREATE TABLE "ClassSession" (id TEXT PRIMARY KEY, code TEXT, semesterId TEXT,
              semesterNumber INTEGER, date TEXT, classId TEXT);
            INSERT INTO "Class" VALUES ('class-1', 'C1', '一班');
            INSERT INTO "Student" VALUES ('student-1', '张三', 'test-S001', 'class-1', '男');
            INSERT INTO "Semester" VALUES ('semester-1', '测试学期', '2026-01-01', '2026-06-30');
            INSERT INTO "ClassSession" VALUES ('session-1', 'test-session-1', 'semester-1', 1,
              '2026-01-02', 'class-1');
            CREATE TABLE "Communication" (id TEXT, summary TEXT);
            INSERT INTO "Communication" VALUES ('private-1', '不得读取的正文');
            '''
        )
        connection.commit()
        connection.close()

    def tearDown(self):
        self.temp.cleanup()

    def test_reads_only_minimal_directory_tables(self):
        snapshot = StudentTrackSQLiteProvider(self.path).snapshot("semester-1", "class-1")
        self.assertEqual(["test-S001"], [item["studentId"] for item in snapshot["students"]])
        self.assertEqual(["test-session-1"], [item["code"] for item in snapshot["sessions"]])
        self.assertNotIn("不得读取", str(snapshot))
        self.assertEqual(20, len(snapshot["version"]))

    def test_connection_rejects_writes(self):
        provider = StudentTrackSQLiteProvider(self.path)
        with provider.connect() as connection:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute('INSERT INTO "Class" VALUES ("class-2", "C2", "二班")')


if __name__ == "__main__":
    unittest.main()
