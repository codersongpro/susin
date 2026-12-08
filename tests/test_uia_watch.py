import os
import re
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import uia_watch  # noqa: E402

PATTERN = re.compile(r'검색\s*결과\s*\(?\s*(\d+)\s*명')


class CountWatcherTest(unittest.TestCase):
    def test_only_result_count_text_is_counted(self):
        w = uia_watch.CountWatcher(PATTERN)
        self.assertFalse(w.push_text('김민혁 [교사]'))
        self.assertFalse(w.push_text(None))
        self.assertEqual(w.mark(), 0)
        self.assertTrue(w.push_text('검색 결과(3명)'))
        self.assertEqual(w.mark(), 1)

    def test_wait_fresh_returns_only_counts_after_the_mark(self):
        w = uia_watch.CountWatcher(PATTERN)
        w.push_text('검색 결과(3명)')          # 앞 검색
        mark = w.mark()
        self.assertIsNone(w.wait_fresh(mark, 0.05), '앞 검색의 수를 새 것으로 주면 안 됩니다')
        threading.Timer(0.05, lambda: w.push_text('검색 결과(1명)')).start()
        self.assertEqual(w.wait_fresh(mark, 2.0), 1)

    def test_wait_fresh_returns_early_on_stop(self):
        w = uia_watch.CountWatcher(PATTERN)
        stop = threading.Event()
        stop.set()
        began = time.monotonic()
        self.assertIsNone(w.wait_fresh(w.mark(), 5.0, stop))
        self.assertLess(time.monotonic() - began, 1.0)

    def test_no_subscription_without_a_window_or_off_windows(self):
        self.assertIsNone(uia_watch.start_count_watch(None, PATTERN, lambda: None))
        if sys.platform != 'win32':
            self.assertIsNone(uia_watch.start_count_watch(10, PATTERN, lambda: None))


if __name__ == '__main__':
    unittest.main()
