"""テスト共通部品"""
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import config  # noqa: E402
from motor import DryRunMotorDriver  # noqa: E402
from servo import DryRunServoOutput, MarkerServo  # noqa: E402
from drive_logic import DriveController  # noqa: E402
from safety import Safety  # noqa: E402


def make_cfg(**overrides):
    d = {k: getattr(config, k) for k in dir(config) if k.isupper()}
    d.update(overrides)
    return types.SimpleNamespace(**d)


class RealServoOutputStub(DryRunServoOutput):
    """実機サーボ扱い（real=True）の記録用スタブ"""
    real = True


def make_robot(real_servo=False, **overrides):
    cfg = make_cfg(**overrides)
    motor = DryRunMotorDriver(cfg, verbose=False)
    out = RealServoOutputStub(verbose=False) if real_servo else DryRunServoOutput(verbose=False)
    servo = MarkerServo(cfg, out)
    drive = DriveController(cfg, motor)
    safety = Safety(cfg, drive, servo)
    servo.start()
    return types.SimpleNamespace(cfg=cfg, motor=motor, servo_out=out, servo=servo,
                                 drive=drive, safety=safety)


def run_ticks(robot, start_ms, end_ms, step=20, feed=None):
    """start_ms〜end_ms の間 control_tick を回す。feed(now) を毎周期呼べる"""
    t = start_ms
    while t <= end_ms:
        if feed:
            feed(t)
        robot.safety.control_tick(t, step)
        t += step
    return t
