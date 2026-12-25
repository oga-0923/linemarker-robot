"""通信確認ツール（tools/comm_check.py）自体のテスト。
PC上で制御コード一式（RobotApp）を起動し、ツールが全項目 OK になること、
実機モードでは許可なしにモーターを一切動かさないことを確かめる。"""
import asyncio
import os
import sys
import unittest

from helpers import make_cfg, ROOT
from motor import DryRunMotorDriver
from servo import DryRunServoOutput
from app import RobotApp

sys.path.insert(0, os.path.join(ROOT, "tools"))
import comm_check  # noqa: E402


class RecordingMotor(DryRunMotorDriver):
    """一度でも出力したか記録する"""

    def __init__(self, cfg):
        super().__init__(cfg, verbose=False)
        self.ever_moved = False

    def set(self, left, right):
        if left or right:
            self.ever_moved = True
        super().set(left, right)


class Base(unittest.IsolatedAsyncioTestCase):
    mode = "sim"
    overrides = {}

    async def asyncSetUp(self):
        cfg = make_cfg(**self.overrides)
        self.motor = RecordingMotor(cfg)
        self.servo_out = DryRunServoOutput(verbose=False)
        self.app = RobotApp(cfg, self.motor, self.servo_out, self.mode,
                            web_root=os.path.join(ROOT, "web"))
        await self.app.start("127.0.0.1", 0)
        self.port = self.app.server._server.sockets[0].getsockname()[1]
        self.lines = []

    async def asyncTearDown(self):
        self.app.shutdown()
        for conn in list(self.app.server.conns.values()):
            await conn.close()
        self.app.server._server.close()
        await self.app.server._server.wait_closed()
        for t in self.app._tasks:
            t.cancel()
        await asyncio.sleep(0.05)

    def checker(self, **kw):
        return comm_check.Checker("127.0.0.1", self.port, out=self.lines.append, **kw)


class TestSimAllPass(Base):
    async def test_all_checks_pass(self):
        ok = await self.checker().run()
        text = "\n".join(self.lines)
        self.assertTrue(ok, text)
        self.assertNotIn("[NG", text)
        for word in ("GET /", "応答時間", "停止ロック", "自動停止", "STOP で即停止", "接続が切れたら停止",
                     "再接続後", "2台目", "前進しながら白線 ON"):
            self.assertIn(word, text)
        self.assertTrue(self.motor.ever_moved)           # 走行確認が実際に行われた
        self.assertFalse(self.motor.is_moving())         # 最後は停止している


class TestCalibratedServo(Base):
    overrides = {"MARKER_UP_US": 1300, "MARKER_DOWN_US": 1700}

    async def test_marker_checks_with_calibration(self):
        ok = await self.checker().run()
        self.assertTrue(ok, "\n".join(self.lines))


class TestRealModeIsGated(Base):
    mode = "real"

    async def test_no_motion_without_permission(self):
        ok = await self.checker(allow_real=False).run()
        text = "\n".join(self.lines)
        self.assertTrue(ok, text)
        self.assertIn("SKIP", text)
        self.assertFalse(self.motor.ever_moved, "実機モードで許可なくモーターに出力した")
        self.assertEqual(self.app.servo.cmd, "off")


class TestPhoneConnected(Base):
    async def test_reports_busy_when_other_device_is_driving(self):
        other = await comm_check.WSClient.connect("127.0.0.1", self.port)
        await other.wait_message("hello")

        async def keep_alive():
            while True:
                await other.request({"t": "d", "c": "stop"})
                await asyncio.sleep(0.1)

        task = asyncio.ensure_future(keep_alive())
        try:
            ok = await self.checker().run()
        finally:
            task.cancel()
            await other.close()
        self.assertFalse(ok)
        self.assertIn("他の端末が操縦中", "\n".join(self.lines))


class TestUnreachable(unittest.IsolatedAsyncioTestCase):
    async def test_unreachable_host(self):
        lines = []
        ok = await comm_check.Checker("127.0.0.1", 9, out=lines.append).run()
        self.assertFalse(ok)
        self.assertIn("接続できません", "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
