# ロボット全体の組み立てと実行（Pico W の main.py と PC の模擬環境で共通）
from compat import asyncio, ticks_ms, ticks_diff, asleep_ms, print_exc, PeriodicTimer, IS_MICROPYTHON
from drive_logic import DriveController
from servo import MarkerServo
from safety import Safety
from web_server import WebServer


class RobotApp:
    def __init__(self, cfg, motor_out, servo_out, mode, web_root="web",
                 extra_routes=None, config_errors=None):
        self.cfg = cfg
        self.motor_out = motor_out
        self.servo_out = servo_out
        self.drive = DriveController(cfg, motor_out)
        self.servo = MarkerServo(cfg, servo_out)
        self.safety = Safety(cfg, self.drive, self.servo)
        self.server = WebServer(cfg, self.safety, mode, web_root, extra_routes,
                                config_errors)
        self.timer = None
        self.wdt = None
        self.inject_fault = False   # 模擬環境・テスト用：制御ループで例外を起こす
        self._tasks = []

    def _watchdog(self):
        self.safety.watchdog_check(ticks_ms())

    async def control_loop(self):
        period = self.cfg.CONTROL_PERIOD_MS
        last = ticks_ms()
        while True:
            now = ticks_ms()
            dt = ticks_diff(now, last)
            last = now
            try:
                if self.inject_fault:
                    self.inject_fault = False
                    raise RuntimeError("模擬的な例外（テスト）")
                self.safety.control_tick(now, dt)
            except Exception as e:
                print("制御ループで例外 → 異常停止")
                print_exc(e)
                self.safety.set_fault("制御プログラムの例外: %s" % e, ticks_ms())
            if self.wdt is not None:
                self.wdt.feed()
            await asleep_ms(period)

    async def start(self, host, port):
        now = ticks_ms()
        self.drive.hard_stop(now)       # 電源投入時は走行停止
        self.servo.start()              # 起動時の白線指令は OFF
        # 停止監視：通信処理（asyncio）から独立したタイマー
        self.timer = PeriodicTimer(self.cfg.WATCHDOG_PERIOD_MS, self._watchdog)
        if IS_MICROPYTHON and self.cfg.USE_HW_WATCHDOG:
            from machine import WDT
            self.wdt = WDT(timeout=self.cfg.HW_WATCHDOG_MS)
        self._tasks.append(asyncio.create_task(self.control_loop()))
        await self.server.start(host, port)

    async def run(self, host, port):
        await self.start(host, port)
        while True:
            await asleep_ms(3600 * 1000)

    def shutdown(self):
        """終了・例外時：走行出力を必ず止める"""
        try:
            if self.timer is not None:
                self.timer.stop()
        finally:
            self.drive.hard_stop(ticks_ms())
