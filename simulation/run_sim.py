"""LineMarker Robot PC模擬環境

Pico W 用と同じ制御コード（safety / drive_logic / servo / web_server / app）を
PC の Python で動かし、操作画面と制御ロジックを実機なしで確認する。

  python simulation/run_sim.py            → http://127.0.0.1:8080/sim  （俯瞰図つき）
                                            http://127.0.0.1:8080/     （操作画面のみ）
  python simulation/run_sim.py --lan      → 同じWi-Fiのスマホからも開ける（0.0.0.0で待受）

モーター・サーボには何も出力しない（DryRun出力）。俯瞰図は左右の出力値から
差動二輪の動きを計算した「目安」で、実機の速度とは一致しない。
"""
import argparse
import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import config as C                      # noqa: E402
import config_check                     # noqa: E402
from compat import asyncio, ticks_ms, asleep_ms   # noqa: E402
from motor import DryRunMotorDriver     # noqa: E402
from servo import DryRunServoOutput     # noqa: E402
from app import RobotApp                # noqa: E402

SIM_WHEEL_MPS_AT_FULL = 0.8   # デューティ1.0のときのタイヤ速度（目安）
SIM_TRACK_M = 0.16            # 左右タイヤの間隔
SIM_MARKER_OFFSET_M = 0.12    # 車軸中心から白線ノズルまで（後方）
TRAIL_MAX = 4000


class Kinematics:
    def __init__(self):
        self.reset()

    def reset(self):
        self.x = 0.0
        self.y = 0.0
        self.th = math.pi / 2          # 上向き
        self.trail = []                # [x, y, 塗っているか]
        self.painted_m = 0.0

    def step(self, dt, out_l, out_r, painting):
        vl = out_l * SIM_WHEEL_MPS_AT_FULL
        vr = out_r * SIM_WHEEL_MPS_AT_FULL
        v = (vl + vr) / 2
        w = (vr - vl) / SIM_TRACK_M
        self.th += w * dt
        self.x += v * math.cos(self.th) * dt
        self.y += v * math.sin(self.th) * dt
        nx = self.x - SIM_MARKER_OFFSET_M * math.cos(self.th)
        ny = self.y - SIM_MARKER_OFFSET_M * math.sin(self.th)
        if self.trail:
            px, py, pp = self.trail[-1]
            d = math.hypot(nx - px, ny - py)
            if d < 0.005 and pp == painting:
                return
            if painting and pp:
                self.painted_m += d
        self.trail.append([round(nx, 3), round(ny, 3), painting])
        if len(self.trail) > TRAIL_MAX:
            self.trail.pop(0)


def main():
    ap = argparse.ArgumentParser(description="LineMarker Robot PC模擬環境")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--lan", action="store_true", help="0.0.0.0で待ち受ける（スマホから確認）")
    ap.add_argument("--quiet", action="store_true", help="模擬出力のログを抑える")
    args = ap.parse_args()

    errors, warnings = config_check.check(C)
    for w in warnings:
        print("[設定注意]", w)
    for e in errors:
        print("[設定エラー]", e)

    motor = DryRunMotorDriver(C, verbose=not args.quiet)
    servo_out = DryRunServoOutput(verbose=not args.quiet)
    kin = Kinematics()
    holder = {}

    def page(path, ctype):
        def h(method, p, q):
            with open(os.path.join(ROOT, path), "rb") as f:
                return "200 OK", ctype, f.read()
        return h

    def sim_state(method, p, q):
        app = holder["app"]
        doc = app.server.status_doc()
        doc.update({
            "x": round(kin.x, 3), "y": round(kin.y, 3), "th": round(kin.th, 3),
            "trail": kin.trail, "painted_m": round(kin.painted_m, 2),
            "motor_state": motor.state, "signals": motor.signals,
            "blocked": app.server.rx_block_until is not None,
            "timeout_ms": C.COMMAND_TIMEOUT_MS,
        })
        return "200 OK", "application/json", json.dumps(doc).encode()

    def sim_block(method, p, q):
        ms = 2000
        for kv in q.split("&"):
            k, _, v = kv.partition("=")
            if k == "ms" and v.isdigit():
                ms = min(int(v), 20000)
        holder["app"].server.rx_block_until = ticks_ms() + ms
        print("[模擬] %d ms 受信を遮断（通信断の再現）" % ms)
        return "200 OK", "application/json", b'{"ok":true}'

    def sim_fault(method, p, q):
        holder["app"].inject_fault = True
        return "200 OK", "application/json", b'{"ok":true}'

    def sim_reboot(method, p, q):
        app = holder["app"]
        s = app.safety
        app.drive.hard_stop(ticks_ms())
        s.fault = None
        s.armed = False
        s.cmd = "stop"
        s.trip_reason = "boot"
        app.servo.start()
        kin.reset()
        print("[模擬] 再起動（異常状態を解除、位置をリセット）")
        return "200 OK", "application/json", b'{"ok":true}'

    routes = {
        "/sim": page("simulation/sim.html", "text/html; charset=utf-8"),
        "/sim/state": sim_state,
        "/sim/block": sim_block,
        "/sim/fault": sim_fault,
        "/sim/reboot": sim_reboot,
    }
    app = RobotApp(C, motor, servo_out, "sim", web_root=os.path.join(ROOT, "web"),
                   extra_routes=routes, config_errors=errors)
    holder["app"] = app

    async def kin_task():
        last = ticks_ms()
        while True:
            await asleep_ms(20)
            now = ticks_ms()
            dt = (now - last) / 1000
            last = now
            painting = app.servo.cmd == "on"
            kin.step(dt, motor.left, motor.right, painting)

    async def run():
        host = "0.0.0.0" if args.lan else "127.0.0.1"
        await app.start(host, args.port)
        asyncio.create_task(kin_task())
        print("=" * 56)
        print(" LineMarker Robot PC模擬環境")
        print(" 俯瞰図つき : http://127.0.0.1:%d/sim" % args.port)
        print(" 操作画面   : http://127.0.0.1:%d/" % args.port)
        if args.lan:
            print(" スマホから : http://<このPCのIPアドレス>:%d/" % args.port)
        print(" 終了       : Ctrl+C")
        print("=" * 56)
        while True:
            await asleep_ms(3600 * 1000)

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
        print("模擬環境を終了しました")


if __name__ == "__main__":
    main()
