"""安全監視：タイムアウト・停止ロック・古いパケット・同時操縦・白線・異常停止"""
import unittest

from helpers import make_robot, run_ticks


def connect_and_arm(r, now=0):
    sid, _ = r.safety.connect(now)
    assert sid is not None
    assert r.safety.on_drive(sid, 1, "stop", now) is None
    return sid


class TestBootAndArm(unittest.TestCase):
    def test_boot_is_stopped_and_latched(self):
        r = make_robot()
        self.assertFalse(r.safety.armed)
        self.assertEqual(r.safety.effective_cmd(), "stop")
        self.assertEqual(r.servo.cmd, "off")           # 起動時の白線指令はOFF
        run_ticks(r, 0, 200)
        self.assertFalse(r.motor.is_moving())

    def test_move_rejected_until_stop_seen(self):
        r = make_robot(ACCEL_PER_S=100.0)
        sid, _ = r.safety.connect(0)
        self.assertEqual(r.safety.on_drive(sid, 1, "fwd", 0), "latched")
        run_ticks(r, 0, 100)
        self.assertFalse(r.motor.is_moving())
        self.assertIsNone(r.safety.on_drive(sid, 2, "stop", 120))
        self.assertIsNone(r.safety.on_drive(sid, 3, "fwd", 140))
        run_ticks(r, 140, 200)
        self.assertTrue(r.motor.is_moving())


class TestCommands(unittest.TestCase):
    def setUp(self):
        self.r = make_robot(ACCEL_PER_S=100.0)
        self.sid = connect_and_arm(self.r)
        self.seq = 1

    def send(self, cmd, now):
        self.seq += 1
        return self.r.safety.on_drive(self.sid, self.seq, cmd, now)

    def drive_for(self, cmd, t0, t1):
        t = t0
        while t <= t1:
            if (t - t0) % 100 == 0:
                self.send(cmd, t)
            self.r.safety.control_tick(t, 20)
            t += 20
        return t

    def test_each_direction(self):
        cfg = self.r.cfg
        expect = {"fwd": (cfg.SPEED_FORWARD, cfg.SPEED_FORWARD),
                  "back": (-cfg.SPEED_BACKWARD, -cfg.SPEED_BACKWARD),
                  "left": (0.0, cfg.SPEED_TURN),
                  "right": (cfg.SPEED_TURN, 0.0)}
        t = 0
        for cmd, (l, r) in expect.items():
            t = self.drive_for(cmd, t, t + 600)     # 反転待ち時間を含めて十分に
            self.assertAlmostEqual(self.r.motor.left, l, msg=cmd)
            self.assertAlmostEqual(self.r.motor.right, r, msg=cmd)
            t = self.drive_for("stop", t, t + 300)
            self.assertFalse(self.r.motor.is_moving(), cmd)

    def test_release_stops_immediately(self):
        t = self.drive_for("fwd", 0, 400)
        self.assertTrue(self.r.motor.is_moving())
        self.send("stop", t)
        self.r.safety.control_tick(t, 20)
        self.assertFalse(self.r.motor.is_moving())

    def test_timeout_stops_within_limit(self):
        t = self.drive_for("fwd", 0, 400)
        last = t - 20 - ((t - 20) % 100)            # 最後に送った時刻
        stopped_at = None
        while t < last + 1000:
            self.r.safety.watchdog_check(t)          # 通信なし（タイマーだけ動く）
            if stopped_at is None and not self.r.motor.is_moving():
                stopped_at = t
            t += 20
        self.assertIsNotNone(stopped_at)
        self.assertLessEqual(stopped_at - last, self.r.cfg.COMMAND_TIMEOUT_MS + 20)
        self.assertGreater(stopped_at - last, self.r.cfg.COMMAND_TIMEOUT_MS - 20)
        self.assertEqual(self.r.safety.trip_reason, "timeout")

    def test_delayed_old_packets_do_not_restart(self):
        t = self.drive_for("fwd", 0, 300)
        # 通信が止まりタイムアウト
        for x in range(t, t + 600, 20):
            self.r.safety.watchdog_check(x)
        self.assertFalse(self.r.safety.armed)
        # 遅れて届いた前進指令（連番は新しいが停止ロック中）→ 走らない
        self.assertEqual(self.send("fwd", t + 700), "latched")
        run_ticks(self.r, t + 700, t + 900)
        self.assertFalse(self.r.motor.is_moving())

    def test_stale_and_duplicate_seq_ignored(self):
        self.send("fwd", 0)
        cur = self.seq
        self.assertEqual(self.r.safety.on_drive(self.sid, cur, "fwd", 50), "stale")      # 重複
        self.assertEqual(self.r.safety.on_drive(self.sid, cur - 1, "back", 60), "stale")  # 古い
        self.assertEqual(self.r.safety.cmd, "fwd")
        # 重複パケットは通信の生存確認にもならない（タイムアウトは延長されない）
        self.assertEqual(self.r.safety.last_valid_ms, 0)

    def test_invalid_command_stops(self):
        self.send("fwd", 0)
        self.assertEqual(self.send("warp", 20), "bad_cmd")
        self.assertEqual(self.r.safety.cmd, "stop")

    def test_estop_always_accepted(self):
        self.drive_for("fwd", 0, 300)
        self.assertIsNone(self.r.safety.on_estop(None, 320))   # 操縦権なしでも
        self.assertFalse(self.r.motor.is_moving())
        self.assertFalse(self.r.safety.armed)

    def test_disconnect_stops(self):
        t = self.drive_for("fwd", 0, 300)
        self.r.safety.disconnect(self.sid, t)
        self.assertFalse(self.r.motor.is_moving())
        self.assertIsNone(self.r.safety.owner)

    def test_fault_latches(self):
        t = self.drive_for("fwd", 0, 300)
        self.r.safety.set_fault("test", t)
        self.assertFalse(self.r.motor.is_moving())
        self.assertEqual(self.send("stop", t + 20), "fault")
        self.assertEqual(self.send("fwd", t + 40), "fault")
        run_ticks(self.r, t + 40, t + 200)
        self.assertFalse(self.r.motor.is_moving())


class TestMultiClientAndReconnect(unittest.TestCase):
    def test_second_client_rejected_while_owner_active(self):
        r = make_robot()
        sid = connect_and_arm(r, 0)
        sid2, _ = r.safety.connect(500)
        self.assertIsNone(sid2)
        self.assertEqual(r.safety.owner, sid)
        # 2台目からの指令は受け付けない
        self.assertEqual(r.safety.on_drive(999, 1, "fwd", 510), "not_owner")

    def test_takeover_after_owner_silent(self):
        r = make_robot()
        sid = connect_and_arm(r, 0)
        silent = r.cfg.CONTROL_RELEASE_MS + 10
        sid2, old = r.safety.connect(silent)
        self.assertIsNotNone(sid2)
        self.assertEqual(old, sid)
        self.assertFalse(r.safety.armed)
        self.assertEqual(r.safety.on_drive(sid, 2, "fwd", silent + 10), "not_owner")

    def test_reconnect_does_not_resume(self):
        r = make_robot(ACCEL_PER_S=100.0)
        sid = connect_and_arm(r, 0)
        r.safety.on_drive(sid, 2, "fwd", 20)
        run_ticks(r, 20, 100)
        self.assertTrue(r.motor.is_moving())
        r.safety.disconnect(sid, 120)
        sid2, _ = r.safety.connect(300)
        # 新しい接続の最初の指令が前進でも走らない
        self.assertEqual(r.safety.on_drive(sid2, 1, "fwd", 320), "latched")
        run_ticks(r, 320, 500)
        self.assertFalse(r.motor.is_moving())


class TestMarker(unittest.TestCase):
    def test_marker_while_driving_and_stopped(self):
        r = make_robot(ACCEL_PER_S=100.0, MARKER_UP_US=1300, MARKER_DOWN_US=1700,
                       SERVO_SLEW_US_PER_S=0)
        sid = connect_and_arm(r, 0)
        r.safety.on_drive(sid, 2, "fwd", 20)
        run_ticks(r, 20, 60)
        self.assertIsNone(r.safety.on_marker(sid, 3, "on", 80))       # 走行中にON
        r.safety.on_drive(sid, 4, "fwd", 100)
        run_ticks(r, 100, 140)
        self.assertTrue(r.motor.is_moving())                           # 走行は継続
        self.assertEqual(r.servo_out.us, 1700)
        self.assertIsNone(r.safety.on_marker(sid, 5, "off", 160))     # 走行中にOFF
        r.safety.on_drive(sid, 6, "fwd", 180)
        run_ticks(r, 180, 220)
        self.assertTrue(r.motor.is_moving())
        self.assertEqual(r.servo_out.us, 1300)
        r.safety.on_drive(sid, 7, "stop", 240)
        run_ticks(r, 240, 260)
        self.assertFalse(r.motor.is_moving())
        self.assertIsNone(r.safety.on_marker(sid, 8, "on", 280))      # 停止中にON
        r.safety.on_drive(sid, 9, "stop", 300)                          # 通常停止で状態維持
        run_ticks(r, 300, 340)
        self.assertEqual(r.servo.cmd, "on")

    def test_uncalibrated_real_servo_never_moves(self):
        r = make_robot(real_servo=True, MARKER_UP_US=None, MARKER_DOWN_US=None)
        sid = connect_and_arm(r, 0)
        self.assertEqual(r.safety.on_marker(sid, 2, "on", 10), "marker_unavailable")
        run_ticks(r, 10, 200)
        self.assertIsNone(r.servo_out.us)                # パルスを一度も出さない
        self.assertEqual(r.servo.cmd, "off")

    def test_dry_run_uncalibrated_tracks_command_only(self):
        r = make_robot(MARKER_UP_US=None, MARKER_DOWN_US=None)
        sid = connect_and_arm(r, 0)
        self.assertIsNone(r.safety.on_marker(sid, 2, "on", 10))
        self.assertEqual(r.servo.cmd, "on")
        self.assertIsNone(r.servo_out.us)

    def test_failsafe_keeps_marker_unless_confirmed(self):
        r = make_robot(MARKER_UP_US=1300, MARKER_DOWN_US=1700, MARKER_RAISE_ON_FAILSAFE=False)
        sid = connect_and_arm(r, 0)
        r.safety.on_marker(sid, 2, "on", 10)
        r.safety.on_estop(sid, 20)
        self.assertEqual(r.servo.cmd, "on")

    def test_failsafe_raises_marker_when_confirmed(self):
        for trigger in ("estop", "timeout", "disconnect"):
            r = make_robot(MARKER_UP_US=1300, MARKER_DOWN_US=1700, MARKER_RAISE_ON_FAILSAFE=True,
                           SERVO_SLEW_US_PER_S=0)
            sid = connect_and_arm(r, 0)
            r.safety.on_marker(sid, 2, "on", 10)
            if trigger == "estop":
                r.safety.on_estop(sid, 20)
            elif trigger == "timeout":
                r.safety.watchdog_check(10 + r.cfg.COMMAND_TIMEOUT_MS + 30)
            else:
                r.safety.disconnect(sid, 20)
            self.assertEqual(r.servo.cmd, "off", trigger)
            self.assertFalse(r.motor.is_moving())

    def test_bad_marker_value(self):
        r = make_robot()
        sid = connect_and_arm(r, 0)
        self.assertEqual(r.safety.on_marker(sid, 2, "half", 10), "bad_cmd")


class TestWatchdogSelfHeal(unittest.TestCase):
    def test_output_left_on_while_latched_is_cut(self):
        r = make_robot()
        r.motor.set(0.3, 0.3)                 # 割り込み競合などで出力が残った想定
        r.safety.watchdog_check(0)
        self.assertFalse(r.motor.is_moving())


if __name__ == "__main__":
    unittest.main()
