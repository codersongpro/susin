"""모니터 여러 대의 좌표 계산 (screen.py). 윈도우 없이 도는 순수 함수만 본다."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import screen  # noqa: E402

# 가운데가 주 모니터, 왼쪽은 좌표가 음수, 오른쪽은 세로로 돌려 위아래가 어긋난 트리플 모니터
TRIPLE = [(0, 0, 2560, 1440), (-1920, 0, 0, 1080), (2560, -300, 3640, 1620)]


class MonitorTest(unittest.TestCase):
    def test_point_is_found_on_each_monitor(self):
        self.assertEqual(screen.monitor_at(100, 100, TRIPLE), (0, 0, 2560, 1440))
        self.assertEqual(screen.monitor_at(-1, 500, TRIPLE), (-1920, 0, 0, 1080))
        self.assertEqual(screen.monitor_at(3000, -200, TRIPLE), (2560, -300, 3640, 1620))

    def test_gap_between_monitors_is_on_no_monitor(self):
        # 왼쪽 모니터는 높이가 1080 이라 그 아래는 빈 곳이다
        self.assertIsNone(screen.monitor_at(-500, 1200, TRIPLE))
        self.assertIsNone(screen.monitor_at(0, 0, []))

    def test_monitors_are_numbered_from_the_left(self):
        self.assertEqual(screen.monitor_number(-10, 10, TRIPLE), 1)
        self.assertEqual(screen.monitor_number(10, 10, TRIPLE), 2)
        self.assertEqual(screen.monitor_number(3000, 10, TRIPLE), 3)
        self.assertIsNone(screen.monitor_number(-500, 1200, TRIPLE))

    def test_region_stays_inside_its_monitor(self):
        left_monitor = (-1920, 0, 0, 1080)
        # 오른쪽 끝(주 모니터와 맞닿은 곳)에 붙어도 주 모니터로 넘어가지 않는다
        left, top, width, height = screen.clamp_region(-5, 2, 320, 13, left_monitor)
        self.assertEqual((left + width, top, width, height), (0, 0, 320, 13))
        # 가운데면 그대로
        self.assertEqual(screen.clamp_region(-1000, 500, 320, 13, left_monitor),
                         (-1160, 494, 320, 13))

    def test_region_bigger_than_the_monitor_shrinks(self):
        self.assertEqual(screen.clamp_region(50, 50, 320, 13, (0, 0, 100, 10)), (0, 0, 100, 10))

    def test_layout_signature_ignores_order(self):
        self.assertEqual(screen.layout_signature(TRIPLE), screen.layout_signature(list(reversed(TRIPLE))))
        self.assertNotEqual(screen.layout_signature(TRIPLE), screen.layout_signature(TRIPLE[:2]))
        self.assertEqual(screen.layout_signature([]), '')

    @unittest.skipIf(sys.platform == 'win32', '윈도우가 아닐 때의 동작')
    def test_off_windows_nothing_is_read_or_clicked(self):
        self.assertEqual(screen.monitor_rects(), [])
        self.assertIsNone(screen.grab(0, 0, 10, 10))
        self.assertFalse(screen.click(10, 10))
        self.assertEqual(screen.enable_dpi_awareness(), 'none')


if __name__ == '__main__':
    unittest.main()
