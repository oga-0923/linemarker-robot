"""サーボ校正チェック・設定ファイル検査（PWMスライス競合など）"""
import unittest

from helpers import make_cfg, RealServoOutputStub
from servo import MarkerServo, DryRunServoOutput, servo_calibration_errors
import config
import config_check


class TestServo(unittest.TestCase):
    def test_uncalibrated_defaults(self):
        cfg = make_cfg(MARKER_UP_US=None, MARKER_DOWN_US=None)
        self.assertTrue(servo_calibration_errors(cfg))
        out = RealServoOutputStub(verbose=False)
        s = MarkerServo(cfg, out)
        s.start()
        self.assertIsNone(out.us)                # 未校正なら起動時もパルスなし
        self.assertFalse(s.ready)

    def test_out_of_range_is_uncalibrated(self):
        cfg = make_cfg(MARKER_UP_US=900, MARKER_DOWN_US=1700, SERVO_MIN_US=1000, SERVO_MAX_US=2000)
        self.assertTrue(servo_calibration_errors(cfg))
        s = MarkerServo(cfg, RealServoOutputStub(verbose=False))
        self.assertFalse(s.calibrated)

    def test_calibrated_starts_up_and_slews(self):
        cfg = make_cfg(MARKER_UP_US=1300, MARKER_DOWN_US=1700, SERVO_SLEW_US_PER_S=1000)
        out = DryRunServoOutput(verbose=False)
        s = MarkerServo(cfg, out)
        s.start()
        self.assertEqual(out.us, 1300)           # 起動時はOFF（上げ位置）
        self.assertTrue(s.command("on"))
        s.tick(100)
        self.assertEqual(out.us, 1400)           # 1000µs/s × 0.1s
        for _ in range(10):
            s.tick(100)
        self.assertEqual(out.us, 1700)
        self.assertFalse(s.command("middle"))


class TestConfigCheck(unittest.TestCase):
    def test_default_config_has_no_errors(self):
        errors, warnings = config_check.check(config)
        self.assertEqual(errors, [])
        self.assertTrue(config.DRY_RUN, "初期設定は DRY_RUN=True")
        self.assertIsNone(config.MARKER_UP_US)
        self.assertTrue(any("未校正" in w for w in warnings))

    def test_slices(self):
        self.assertEqual(config_check.pwm_slice(2), 1)
        self.assertEqual(config_check.pwm_slice(6), 3)
        self.assertEqual(config_check.pwm_slice(15), 7)
        self.assertEqual(config_check.pwm_slice(16), 0)
        self.assertEqual(config_check.pwm_channel(15), "B")

    def test_pwm_frequency_conflict_detected(self):
        # GP2(スライス1A, 20kHz) と GP3(スライス1B, 50Hz)
        cfg = make_cfg(PIN_SERVO=3, PIN_LEFT_IN1=10)
        errors, _ = config_check.check(cfg)
        self.assertTrue(any("競合" in e for e in errors), errors)

    def test_same_pwm_output_detected(self):
        # GP2 と GP18 は同じスライス1 A
        cfg = make_cfg(PIN_SERVO=18, SERVO_PWM_FREQ=20000)
        errors, _ = config_check.check(cfg)
        self.assertTrue(any("同じPWM出力" in e for e in errors), errors)

    def test_wifi_pins_and_duplicates(self):
        errors, _ = config_check.check(make_cfg(PIN_STBY=23))
        self.assertTrue(any("無線" in e for e in errors))
        errors, _ = config_check.check(make_cfg(PIN_STBY=2))
        self.assertTrue(any("同じ GP2" in e for e in errors))

    def test_password_and_ranges(self):
        errors, _ = config_check.check(make_cfg(WIFI_PASSWORD="short"))
        self.assertTrue(errors)
        errors, _ = config_check.check(make_cfg(SPEED_FORWARD=1.5))
        self.assertTrue(errors)
        errors, _ = config_check.check(make_cfg(STOP_MODE="drift"))
        self.assertTrue(errors)
        errors, _ = config_check.check(make_cfg(MARKER_UP_US=1300, MARKER_DOWN_US=2400))
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
