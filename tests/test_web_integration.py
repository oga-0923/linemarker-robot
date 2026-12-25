"""結合テスト：実際の HTTP / WebSocket サーバー（app.RobotApp）に PC から接続する。
停止監視は別スレッドのタイマー、制御はasyncioのループで、Pico W と同じ構成で動く。"""
import asyncio
import base64
import json
import os
import struct
import time
import unittest

from helpers import make_cfg, ROOT
from motor import DryRunMotorDriver
from servo import DryRunServoOutput
from app import RobotApp
from web_server import ws_accept_key, _sha1_py


class WSClient:
    def __init__(self, reader, writer):
        self.r = reader
        self.w = writer
        self.seq = 0

    @classmethod
    async def connect(cls, port):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        key = base64.b64encode(os.urandom(16))
        writer.write(b"GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n"
                     b"Connection: Upgrade\r\nSec-WebSocket-Key: " + key +
                     b"\r\nSec-WebSocket-Version: 13\r\n\r\n")
        await writer.drain()
        status = await reader.readline()
        assert b"101" in status, status
        accept = None
        while True:
            h = await reader.readline()
            if h == b"\r\n":
                break
            if h.lower().startswith(b"sec-websocket-accept:"):
                accept = h.split(b":", 1)[1].strip()
        assert accept == ws_accept_key(key), "accept key mismatch"
        return cls(reader, writer)

    async def send_raw(self, obj):
        payload = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(payload)
        hdr = bytes([0x81, 0x80 | n]) if n < 126 else bytes([0x81, 0x80 | 126]) + struct.pack(">H", n)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.w.write(hdr + mask + body)
        await self.w.drain()

    async def send(self, obj):
        self.seq += 1
        obj["s"] = self.seq
        await self.send_raw(obj)

    async def recv(self, timeout=1.0):
        h = await asyncio.wait_for(self.r.readexactly(2), timeout)
        op = h[0] & 0x0F
        n = h[1] & 0x7F
        if n == 126:
            n = struct.unpack(">H", await self.r.readexactly(2))[0]
        data = await self.r.readexactly(n) if n else b""
        if op == 0x8:
            return {"t": "_close"}
        return json.loads(data)

    async def recv_type(self, t, timeout=1.0):
        end = time.monotonic() + timeout
        while True:
            msg = await self.recv(max(0.01, end - time.monotonic()))
            if msg.get("t") == t:
                return msg

    async def latest_st(self):
        """受信バッファに溜まった状態をすべて読み、最新の状態を返す"""
        last = None
        while True:
            try:
                msg = await self.recv(0.15)
            except asyncio.TimeoutError:
                break
            if msg.get("t") == "st":
                last = msg
        assert last is not None
        return last

    async def close(self):
        try:
            self.w.close()
            await self.w.wait_closed()
        except Exception:
            pass


class IntegrationBase(unittest.IsolatedAsyncioTestCase):
    overrides = {}

    async def asyncSetUp(self):
        cfg = make_cfg(ACCEL_PER_S=100.0, MARKER_UP_US=1300, MARKER_DOWN_US=1700,
                       SERVO_SLEW_US_PER_S=0, **self.overrides)
        self.cfg = cfg
        self.motor = DryRunMotorDriver(cfg, verbose=False)
        self.servo_out = DryRunServoOutput(verbose=False)
        self.app = RobotApp(cfg, self.motor, self.servo_out, "sim",
                            web_root=os.path.join(ROOT, "web"))
        await self.app.start("127.0.0.1", 0)
        self.port = self.app.server._server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.app.shutdown()
        for conn in list(self.app.server.conns.values()):
            await conn.close()
        self.app.server._server.close()
        await self.app.server._server.wait_closed()
        for t in self.app._tasks:
            t.cancel()
        await asyncio.sleep(0.05)

    async def open_client(self):
        c = await WSClient.connect(self.port)
        hello = await c.recv_type("hello")
        self.assertEqual(hello["mode"], "sim")
        await c.send({"t": "d", "c": "stop"})
        await c.recv_type("st")
        return c

    async def hold(self, c, cmd, ms):
        """ボタンを押し続ける = 100msごとに同じ指令を送る"""
        end = time.monotonic() + ms / 1000
        while time.monotonic() < end:
            await c.send({"t": "d", "c": cmd})
            await asyncio.sleep(0.1)

    async def wait_stopped(self, limit_ms):
        t0 = time.monotonic()
        while self.motor.is_moving():
            if (time.monotonic() - t0) * 1000 > limit_ms:
                return None
            await asyncio.sleep(0.005)
        return (time.monotonic() - t0) * 1000


class TestHttp(IntegrationBase):
    async def test_static_files_served(self):
        for path, word in (("/", b"LineMarker Robot"), ("/style.css", b"--bg"),
                           ("/controller.js", b"resolveDrive")):
            r, w = await asyncio.open_connection("127.0.0.1", self.port)
            w.write(("GET %s HTTP/1.1\r\nHost: x\r\n\r\n" % path).encode())
            await w.drain()
            data = await r.read()
            w.close()
            self.assertIn(b"200 OK", data.split(b"\r\n")[0], path)
            self.assertIn(word, data, path)
            # 外部CDNを使っていないこと
            body = data.split(b"\r\n\r\n", 1)[1]
            self.assertNotIn(b"http://", body.replace(b"http://127.0.0.1", b""), path)
            self.assertNotIn(b"https://", body, path)

    async def test_status_api(self):
        r, w = await asyncio.open_connection("127.0.0.1", self.port)
        w.write(b"GET /api/status HTTP/1.1\r\nHost: x\r\n\r\n")
        await w.drain()
        data = await r.read()
        w.close()
        doc = json.loads(data.split(b"\r\n\r\n", 1)[1])
        self.assertEqual(doc["d"], "stop")
        self.assertEqual(doc["m"], "off")

    async def test_sha1_fallback_matches(self):
        import hashlib
        for data in (b"", b"abc", b"x" * 200):
            self.assertEqual(_sha1_py(data), hashlib.sha1(data).digest())


class TestDriving(IntegrationBase):
    async def test_all_directions_and_stop(self):
        c = await self.open_client()
        for cmd, expect in (("fwd", (1, 1)), ("back", (-1, -1)), ("left", (0, 1)), ("right", (1, 0))):
            await self.hold(c, cmd, 500)
            sl = (self.motor.left > 0) - (self.motor.left < 0)
            sr = (self.motor.right > 0) - (self.motor.right < 0)
            self.assertEqual((sl, sr), expect, cmd)
            await c.send({"t": "d", "c": "stop"})
            self.assertIsNotNone(await self.wait_stopped(100), cmd)
            await self.hold(c, "stop", 300)
        await c.close()

    async def test_marker_during_drive_sequence(self):
        """① 前進を押し続ける ② 白線ON ③ 前進しながら ④ 白線OFF ⑤ 前進継続 ⑥ 離して停止"""
        c = await self.open_client()
        await self.hold(c, "fwd", 300)
        self.assertTrue(self.motor.is_moving())
        await c.send({"t": "m", "v": "on"})
        await self.hold(c, "fwd", 300)
        self.assertTrue(self.motor.is_moving())
        self.assertEqual(self.servo_out.us, 1700)
        await c.send({"t": "m", "v": "off"})
        await self.hold(c, "fwd", 300)
        self.assertTrue(self.motor.is_moving())
        self.assertEqual(self.servo_out.us, 1300)
        await c.send({"t": "d", "c": "stop"})
        self.assertIsNotNone(await self.wait_stopped(100))
        await c.close()

    async def test_estop_button(self):
        c = await self.open_client()
        await self.hold(c, "fwd", 300)
        await c.send({"t": "e"})
        self.assertIsNotNone(await self.wait_stopped(100))
        # 停止ボタン後、前進を送り続けても停止ロックで走らない
        await self.hold(c, "fwd", 300)
        self.assertFalse(self.motor.is_moving())
        await c.close()


class TestFailsafe(IntegrationBase):
    async def test_comm_silence_timeout(self):
        c = await self.open_client()
        await self.hold(c, "fwd", 300)
        self.assertTrue(self.motor.is_moving())
        # 指令を止める（接続は残したまま＝電波が届かない状態）
        t = await self.wait_stopped(1000)
        self.assertIsNotNone(t)
        # 最後の送信から 350ms + 監視周期 程度で止まる（最後の送信はhold終了の約0〜100ms前）
        self.assertLess(t, self.cfg.COMMAND_TIMEOUT_MS + 100)
        self.assertEqual(self.app.safety.trip_reason, "timeout")
        # 通信回復しても前進指令だけでは再発進しない
        await self.hold(c, "fwd", 300)
        self.assertFalse(self.motor.is_moving())
        st = await c.latest_st()
        self.assertFalse(st["armed"])
        await c.close()

    async def test_socket_close_stops(self):
        c = await self.open_client()
        await self.hold(c, "fwd", 300)
        await c.close()                    # ブラウザ終了・アプリ切替で切断
        self.assertIsNotNone(await self.wait_stopped(300))

    async def test_bye_stops(self):
        c = await self.open_client()
        await self.hold(c, "fwd", 300)
        await c.send({"t": "bye"})
        self.assertIsNotNone(await self.wait_stopped(200))
        await c.close()

    async def test_reconnect_no_auto_resume(self):
        c = await self.open_client()
        await self.hold(c, "fwd", 300)
        await c.close()
        await self.wait_stopped(300)
        await asyncio.sleep(0.1)
        c2 = await WSClient.connect(self.port)
        await c2.recv_type("hello")
        await self.hold(c2, "fwd", 400)    # いきなり前進（停止指令を送っていない）
        self.assertFalse(self.motor.is_moving())
        await c2.send({"t": "d", "c": "stop"})
        await self.hold(c2, "fwd", 300)    # 停止→前進で初めて走る
        self.assertTrue(self.motor.is_moving())
        await c2.close()

    async def test_second_device_busy(self):
        c = await self.open_client()
        await self.hold(c, "fwd", 200)
        c2 = await WSClient.connect(self.port)
        msg = await c2.recv()
        self.assertEqual(msg["t"], "busy")
        await self.hold(c, "fwd", 200)
        self.assertTrue(self.motor.is_moving())     # 1台目の操縦は継続
        await c.close()
        await c2.close()

    async def test_simulated_packet_loss(self):
        c = await self.open_client()
        await self.hold(c, "fwd", 300)
        from compat import ticks_ms
        self.app.server.rx_block_until = ticks_ms() + 800
        t0 = time.monotonic()
        await self.hold(c, "fwd", 1200)             # 送り続けるが途中800msは届かない
        self.assertFalse(self.motor.is_moving())   # 遮断解除後も再発進しない
        self.assertEqual(self.app.safety.trip_reason, "timeout")
        await c.close()

    async def test_control_exception_stops(self):
        c = await self.open_client()
        await self.hold(c, "fwd", 300)
        self.app.inject_fault = True
        self.assertIsNotNone(await self.wait_stopped(200))
        self.assertIsNotNone(self.app.safety.fault)
        await c.send({"t": "d", "c": "stop"})
        await self.hold(c, "fwd", 300)
        self.assertFalse(self.motor.is_moving())
        st = await c.latest_st()
        self.assertTrue(st["fault"])
        await c.close()

    async def test_garbage_input_is_ignored(self):
        c = await self.open_client()
        await c.send_raw({"t": "d", "c": "fwd"})    # 連番なし
        await c.send_raw([1, 2, 3])
        c.w.write(bytes([0x81, 0x83]) + b"\x00\x00\x00\x00" + b"{{{")
        await c.w.drain()
        await asyncio.sleep(0.2)
        self.assertFalse(self.motor.is_moving())
        await self.hold(c, "fwd", 300)              # 接続は生きている
        self.assertTrue(self.motor.is_moving())
        await c.close()


class TestTakeover(IntegrationBase):
    overrides = {"CONTROL_RELEASE_MS": 400, "SESSION_IDLE_CLOSE_MS": 5000}

    async def test_takeover_after_silence(self):
        c = await self.open_client()
        await self.hold(c, "fwd", 200)
        await asyncio.sleep(0.6)                    # 1台目が無通信（画面ロックなど）
        self.assertFalse(self.motor.is_moving())
        c2 = await WSClient.connect(self.port)
        hello = await c2.recv_type("hello")
        self.assertEqual(hello["t"], "hello")
        await c2.send({"t": "d", "c": "stop"})
        await self.hold(c2, "fwd", 300)
        self.assertTrue(self.motor.is_moving())
        await c2.close()
        await c.close()


if __name__ == "__main__":
    unittest.main()
