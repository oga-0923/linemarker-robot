"""走行ロジック：前進・後退・旋回・停止・補正・反転・急反転防止"""
import unittest

from helpers import make_cfg
from drive_logic import wheel_targets, WheelRamp, DriveController
from motor import DryRunMotorDriver, wheel_signal


class TestWheelTargets(unittest.TestCase):
    def setUp(self):
        self.cfg = make_cfg(SPEED_FORWARD=0.35, SPEED_BACKWARD=0.3, SPEED_TURN=0.3,
                            LEFT_TRIM=1.0, RIGHT_TRIM=1.0, MAX_DUTY=0.6)

    def test_forward(self):
        self.assertEqual(wheel_targets("fwd", self.cfg), (0.35, 0.35))

    def test_backward(self):
        self.assertEqual(wheel_targets("back", self.cfg), (-0.3, -0.3))

    def test_left_turn_left_stopped_right_forward(self):
        self.assertEqual(wheel_targets("left", self.cfg), (0.0, 0.3))

    def test_right_turn_right_stopped_left_forward(self):
        self.assertEqual(wheel_targets("right", self.cfg), (0.3, 0.0))

    def test_stop_and_unknown(self):
        self.assertEqual(wheel_targets("stop", self.cfg), (0.0, 0.0))
        self.assertEqual(wheel_targets("jump", self.cfg), (0.0, 0.0))
        self.assertEqual(wheel_targets(None, self.cfg), (0.0, 0.0))

    def test_trim_individual(self):
        cfg = make_cfg(SPEED_FORWARD=0.4, LEFT_TRIM=0.9, RIGHT_TRIM=1.0, MAX_DUTY=1.0)
        l, r = wheel_targets("fwd", cfg)
        self.assertAlmostEqual(l, 0.36)
        self.assertAlmostEqual(r, 0.4)

    def test_max_duty_cap(self):
        cfg = make_cfg(SPEED_FORWARD=0.9, LEFT_TRIM=1.5, MAX_DUTY=0.5)
        self.assertEqual(wheel_targets("fwd", cfg), (0.5, 0.5))


class TestWheelSignal(unittest.TestCase):
    def test_direction_and_invert(self):
        self.assertEqual(wheel_signal(0.5, False)[:2], (1, 0))
        self.assertEqual(wheel_signal(-0.5, False)[:2], (0, 1))
        self.assertEqual(wheel_signal(0.5, True)[:2], (0, 1))   # 回転方向を設定で反転
        self.assertEqual(wheel_signal(0.0, True), (0, 0, 0))
        self.assertEqual(wheel_signal(1.0, False)[2], 65535)

    def test_invert_config_applies_in_driver(self):
        cfg = make_cfg(LEFT_MOTOR_INVERT=True, RIGHT_MOTOR_INVERT=False)
        m = DryRunMotorDriver(cfg, verbose=False)
        m.set(0.4, 0.4)
        self.assertEqual(m.signals[0][:2], (0, 1))
        self.assertEqual(m.signals[1][:2], (1, 0))


class TestRamp(unittest.TestCase):
    def test_accelerates_gradually_stops_immediately(self):
        r = WheelRamp(accel_per_s=1.0, reverse_dwell_ms=200)
        r.update(0.5, 0, 0)
        self.assertEqual(r.out, 0.0)
        r.update(0.5, 100, 100)
        self.assertAlmostEqual(r.out, 0.1)
        for t in range(200, 1000, 100):
            r.update(0.5, 100, t)
        self.assertAlmostEqual(r.out, 0.5)
        r.update(0.0, 20, 1000)            # 停止は即時
        self.assertEqual(r.out, 0.0)

    def test_reverse_requires_stop_and_dwell(self):
        r = WheelRamp(accel_per_s=10.0, reverse_dwell_ms=200)
        r.update(0.3, 100, 0)
        self.assertAlmostEqual(r.out, 0.3)
        r.update(-0.3, 20, 1000)           # 逆転指令 → まず0
        self.assertEqual(r.out, 0.0)
        r.update(-0.3, 20, 1100)           # 待ち時間中は0のまま
        self.assertEqual(r.out, 0.0)
        r.update(-0.3, 20, 1199)
        self.assertEqual(r.out, 0.0)
        r.update(-0.3, 20, 1220)           # 200ms経過後に逆転開始
        self.assertLess(r.out, 0.0)

    def test_same_direction_restart_no_dwell(self):
        r = WheelRamp(accel_per_s=10.0, reverse_dwell_ms=200)
        r.update(0.3, 100, 0)
        r.update(0.0, 20, 100)
        r.update(0.3, 20, 120)
        self.assertGreater(r.out, 0.0)


class TestDriveController(unittest.TestCase):
    def test_controller_outputs_to_motor(self):
        cfg = make_cfg(ACCEL_PER_S=100.0)
        m = DryRunMotorDriver(cfg, verbose=False)
        d = DriveController(cfg, m)
        d.update("fwd", 0)
        d.update("fwd", 20)
        self.assertEqual(m.state, "drive")
        self.assertAlmostEqual(m.left, cfg.SPEED_FORWARD)
        d.update("stop", 40)
        self.assertEqual(m.left, 0)
        self.assertEqual(m.state, "brake")
        d.update("fwd", 60)
        d.update("fwd", 80)
        d.hard_stop(100)
        self.assertEqual(m.state, "standby")
        self.assertFalse(d.is_moving())


if __name__ == "__main__":
    unittest.main()
