import sys
import threading
import time
import unittest

from wecomcatch.native_worker import JSONLineWorker, WorkerStopped


class WorkerTests(unittest.TestCase):
    def worker(self, program, **kwargs):
        worker = JSONLineWorker(sys.executable, "-u", "-c", program, **kwargs)
        self.addCleanup(worker.close)
        return worker

    def test_one_process_partial_frames_and_unicode(self):
        worker = self.worker("import sys, json;\nfor line in sys.stdin: print(line.strip())")
        self.assertEqual(worker.request("测试\\n"), "测试\\n")
        pid = worker.process.pid
        payload = {"text": "题目" * 40000}
        self.assertEqual(worker.request(payload), payload)
        self.assertEqual(pid, worker.process.pid)
        worker.close()
        self.assertIsNone(worker.process)

    def test_reject_missing_oversize_and_bad_frames(self):
        for script in ["pass", "print('x'*100)", "print('not json')"]:
            worker = self.worker(script, limit=32)
            with self.assertRaises((OSError, ValueError)):
                worker.request({})
            self.assertIsNone(worker.process)

    def test_stop_mid_frame_and_timeout(self):
        script = "import time;print('[',end='',flush=True);time.sleep(10)"
        worker = self.worker(script, timeout=2)
        cancel = threading.Event()
        timer = threading.Timer(0.15, cancel.set)
        timer.start()
        start = time.monotonic()
        with self.assertRaises(WorkerStopped):
            worker.request({}, cancel)
        self.assertLess(time.monotonic() - start, 1)
        self.assertIsNone(worker.process)
        slow = self.worker(script, timeout=0.15)
        with self.assertRaises(TimeoutError):
            slow.request({})
        self.assertIsNone(slow.process)
