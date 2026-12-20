"""Synthetic loads, never allocate memory to trip a threshold."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from adapters.camera import MemoryGuard
from app.web.resources import Budget, LIMITS, Meter, delta


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.b = Budget(0)
        self.b.request("full", 0)

    def poll(self, now, cpu=0., mem=30, avail=2048, commit=80.):
        self.b.update(now, dict(cpu=cpu, ws=mem, available_mib=avail, commit_pct=commit), True)
        return self.b.level

    def test_guard_equality_and_precedence(self):
        self.assertTrue(MemoryGuard.can_start(dict(available_mib=819.2, commit_pct=95)))
        for row in [dict(available_mib=819.1, commit_pct=1), dict(available_mib=900, commit_pct=95.1)]:
            self.assertFalse(MemoryGuard.can_start(row))
        for a, c, target in [(1199, 80, 3.25), (1200, 93.5, 3.25), (1200, 93.49, 4)]:
            self.assertEqual(MemoryGuard.target_hz(dict(available_mib=a, commit_pct=c)), target)
        self.assertEqual(self.poll(5, avail=819.19), 0)
        self.assertTrue(self.b.warning)
        self.assertEqual(self.poll(10, avail=819.2), 0)
        self.assertEqual(self.poll(15, avail=800), 0)
        self.assertEqual(self.poll(20, avail=810), 3)
        self.assertEqual(self.b.reason, "系统余量不足")
        for t in range(25, 180, 5):
            self.assertEqual(self.poll(t), 3)
        self.b.request("full", 180, restart=True)
        self.assertEqual(self.b.level, 0)

    def test_guard_commit_needs_unbroken_thirty(self):
        for t in range(5, 35, 5):
            self.assertEqual(self.poll(t, commit=95.1), 0)
        self.poll(35, commit=95.)
        for t in range(40, 70, 5):
            self.assertEqual(self.poll(t, commit=95.1), 0)
        self.assertEqual(self.poll(70, commit=95.1), 3)

    def test_commit_clock_and_low_memory_streak_are_independent(self):
        for t in range(0, 30, 5):
            self.assertEqual(self.poll(t, avail=800 if t==15 else 1300, commit=96), 0)
        self.assertEqual(self.poll(30, commit=96, avail=800), 3)

    def test_new_capture_has_no_prior_low_memory_streak(self):
        self.assertEqual(self.poll(5, avail=800), 0)
        self.b.update(10, dict(available_mib=780, commit_pct=90, cpu=0, ws=20), False)
        self.assertEqual(self.poll(15, avail=800), 0)
        self.assertEqual(self.poll(20, avail=800), 3)

    def test_meter_breaks_streak_on_missing_sample_or_replaced_feed(self):
        def low(t):
            return dict(at=t, system=dict(available_mib=800, commit_pct=80),
                        parts={"backend": dict(pid=1, seconds=0, private_ws_mib=32, private_mib=33)})
        meter = Meter(0, read=Mock(side_effect=[low(0), OSError(), low(10), low(15), low(20)]))
        sensors = SimpleNamespace(feed=object(), frames=0)
        for t in (0, 5, 10, 15, 20):
            if t == 15:
                sensors.feed = object()
            meter.poll(t, sensors, False)
            self.assertEqual(meter.budget.level, 3 if t == 20 else 0)

    def test_isolated_peak_counts_and_user_switch_resets(self):
        for mode, (cpu, mem) in LIMITS.items():
            self.b.request(mode, 0, restart=True)
            self.assertEqual(self.poll(5, cpu=cpu, mem=mem+.01), 0)
            for t in range(10, 80, 5):
                self.assertEqual(self.poll(t, cpu=cpu, mem=mem), 0)
            self.assertAlmostEqual(self.b.peak, mem+.01)
            self.b.request(mode, 85)
            self.assertAlmostEqual(self.b.peak, mem+.01)
        self.b.request("idle", 90)
        self.assertEqual(self.b.peak, 0)
        self.assertFalse(self.b.values)

    def test_memory_three_then_each_full_minute(self):
        for t in range(5, 140, 5):
            expected = 0 if t < 15 else 1 if t < 75 else 2 if t < 135 else 3
            self.assertEqual(self.poll(t, mem=601), expected)
            self.assertEqual(self.b.requested, "full")
        self.assertEqual([r["duration"] for r in self.b.events], [15, 60, 60])

    def test_mode_duration_is_local_to_requested_tier(self):
        self.b.request("background", 900)
        for t in (905, 910, 915):
            self.poll(t, mem=380)
        self.assertEqual(self.b.events[-1]["duration"], 15)
        self.assertEqual(self.b.events[-1]["request"], "background")
        self.b.request("full", 943)
        self.assertEqual(self.b.events[-1]["duration"], 28)
        self.assertEqual(self.b.info(955)["duration"], 12)
        self.assertEqual(self.b.reason, "")

    def test_cpu_roll_and_no_oscillation(self):
        for t in range(5, 60, 5):
            self.assertEqual(self.poll(t, cpu=11), 0)
        self.assertEqual(self.poll(60, cpu=11), 1)
        for t in range(65, 120, 5):
            self.assertEqual(self.poll(t, cpu=11), 1)
        self.assertEqual(self.poll(120, cpu=11), 2)
        for t in range(125, 180, 5):
            self.assertEqual(self.poll(t), 2)
        self.assertEqual(self.poll(180), 1)
        self.assertEqual(self.poll(185, avail=1100), 1)
        for t in range(190, 245, 5):
            self.assertEqual(self.poll(t), 1)
        self.assertEqual(self.poll(245), 0)
        self.assertEqual(len(self.b.events), 4)

    def test_warning_and_suspend_do_not_count_for_recovery(self):
        for t in range(5, 20, 5):
            self.poll(t, mem=605)
        self.assertEqual(self.poll(20, commit=93.5), 1)
        self.assertEqual(self.poll(120), 1)
        self.assertEqual(self.poll(125), 1)
        for t in range(130, 180, 5):
            self.assertEqual(self.poll(t), 1)
        self.assertEqual(self.poll(180), 0)

    def test_process_delta_new_child_and_real_zero(self):
        part = dict(pid=4, seconds=20., private_ws_mib=12, private_mib=14)
        base = dict(at=2, system={}, parts={"backend": part})
        self.assertIsNone(delta(base, None)["cpu"])
        next_row = dict(at=7, system={}, parts={"backend": part, "vision": part | dict(pid=8, seconds=2)})
        output = delta(next_row, base)
        self.assertEqual(output["ws"], 24)
        self.assertEqual(output["parts"]["backend"]["cpu"], 0.)
        self.assertAlmostEqual(output["cpu"], 40/os.cpu_count())

    def test_sleep_does_not_count_toward_second_level(self):
        for t in (5,10,15):
            self.poll(t, mem=601)
        for t in range(120,180,5):
            self.assertEqual(self.poll(t, mem=601), 1)
        self.assertEqual(self.poll(180, mem=601), 2)
