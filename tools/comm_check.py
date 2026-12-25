"""LineMarker 通信確認ツール（PC で実行）

PC を Pico W の Wi-Fi「LineMarker」に接続してから実行すると、
操作画面の配信・WebSocket・応答時間・停止ロック・タイムアウト停止・
切断時停止・同時操縦の禁止などを自動で調べ、結果を表示・保存する。

  python tools\\comm_check.py                       … Pico W（http://192.168.4.1/）
  python tools\\comm_check.py --host 127.0.0.1 --port 8080   … PC模擬環境

★安全のため：Pico W が「実機モード」（DRY_RUN=False）のときは、
  モーターやサーボが動く確認を自動ではスキップする。
  タイヤを浮かせた状態で確認するときだけ --allow-real を付ける（確認の入力あり）。
★スマホの操作画面は閉じておく（操縦は1台だけなので、ツールが接続できない）。

Python 3.8 以上の標準ライブラリだけで動く（追加インストール不要）。
"""
import argparse
import asyncio
import base64
import datetime
import hashlib
import json
import os
import struct
import sys
import time

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
LABEL = {"stop": "停止", "fwd": "前進", "back": "後退", "left": "左旋回", "right": "右旋回"}
EXPECT_SIGN = {"fwd": (1, 1), "back": (-1, -1), "left": (0, 1), "right": (1, 0)}


def _sign(v):
    return (v > 0) - (v < 0)


class WSClient:
    """最小限の WebSocket クライアント（受信は裏のタスクで常に読み続ける）"""

    def __init__(self, reader, writer):
        self.r = reader
        self.w = writer
        self.seq = 0
        self.pending = {}
        self.messages = []          # hello / busy など
        self.last_st = None
        self.closed = False
        self._task = asyncio.ensure_future(self._reader())

    @classmethod
    async def connect(cls, host, port, timeout=3.0):
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        key = base64.b64encode(os.urandom(16))
        writer.write(b"GET /ws HTTP/1.1\r\nHost: " + host.encode() + b"\r\nUpgrade: websocket\r\n"
                     b"Connection: Upgrade\r\nSec-WebSocket-Key: " + key +
                     b"\r\nSec-WebSocket-Version: 13\r\n\r\n")
        await writer.drain()
        status = await asyncio.wait_for(reader.readline(), timeout)
        if b"101" not in status:
            raise RuntimeError("WebSocket ハンドシェイク失敗: %r" % status)
        accept = None
        while True:
            h = await asyncio.wait_for(reader.readline(), timeout)
            if h in (b"\r\n", b""):
                break
            if h.lower().startswith(b"sec-websocket-accept:"):
                accept = h.split(b":", 1)[1].strip()
        expect = base64.b64encode(hashlib.sha1(key + GUID).digest())
        if accept != expect:
            raise RuntimeError("Sec-WebSocket-Accept が不正")
        return cls(reader, writer)

    async def _reader(self):
        try:
            while True:
                h = await self.r.readexactly(2)
                op = h[0] & 0x0F
                n = h[1] & 0x7F
                if n == 126:
                    n = struct.unpack(">H", await self.r.readexactly(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", await self.r.readexactly(8))[0]
                data = await self.r.readexactly(n) if n else b""
                if op == 0x8:
                    break
                if op != 0x1:
                    continue
                msg = json.loads(data)
                if msg.get("t") == "st":
                    self.last_st = msg
                    fut = self.pending.pop(msg.get("a"), None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                else:
                    self.messages.append(msg)
        except Exception:
            pass
        finally:
            self.closed = True
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("closed"))

    async def send_raw(self, obj):
        payload = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(payload)
        hdr = bytes([0x81, 0x80 | n]) if n < 126 else bytes([0x81, 0xFE]) + struct.pack(">H", n)
        self.w.write(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
        await self.w.drain()

    async def request(self, obj, timeout=1.0, seq=None):
        """連番を付けて送り、その連番への応答（状態）を待つ"""
        if seq is None:
            self.seq += 1
            seq = self.seq
        obj = dict(obj, s=seq)
        fut = asyncio.get_running_loop().create_future()
        self.pending[seq] = fut
        await self.send_raw(obj)
        return await asyncio.wait_for(fut, timeout)

    async def wait_message(self, t, timeout=2.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for m in self.messages:
                if m.get("t") == t:
                    return m
            if self.closed:
                break
            await asyncio.sleep(0.02)
        return None

    async def close(self):
        try:
            self.w.close()
        except Exception:
            pass
        self._task.cancel()


class Checker:
    def __init__(self, host, port, allow_real=False, confirm=True, out=print):
        self.host = host
        self.port = port
        self.allow_real = allow_real
        self.confirm = confirm
        self.out = out
        self.results = []           # (結果, 項目, 詳細)  結果: OK / NG / SKIP / INFO
        self.mode = None
        self.timeout_ms = 350
        self.send_ms = 100

    # ------------------------------------------------------------ 記録
    def rec(self, result, name, detail=""):
        self.results.append((result, name, detail))
        self.out("  [%-4s] %s%s" % (result, name, ("  … " + detail) if detail else ""))

    def check(self, cond, name, detail=""):
        self.rec("OK" if cond else "NG", name, detail)
        return cond

    # ------------------------------------------------------------ HTTP
    async def http_get(self, path, timeout=3.0):
        r, w = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), timeout)
        try:
            w.write(("GET %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n"
                     % (path, self.host)).encode())
            await w.drain()
            data = await asyncio.wait_for(r.read(), timeout)
        finally:
            w.close()
        head, _, body = data.partition(b"\r\n\r\n")
        code = int(head.split(b" ")[1]) if head.startswith(b"HTTP/") else 0
        return code, body

    async def status(self):
        code, body = await self.http_get("/api/status")
        if code != 200:
            raise RuntimeError("/api/status が %d" % code)
        return json.loads(body)

    async def wait_status(self, pred, limit_s=2.0):
        """条件を満たすまで /api/status を読み続け、(経過秒, 状態) を返す"""
        t0 = time.monotonic()
        while True:
            st = await self.status()
            if pred(st):
                return time.monotonic() - t0, st
            if time.monotonic() - t0 > limit_s:
                return None, st
            await asyncio.sleep(0.02)

    # ------------------------------------------------------------ 補助
    async def hold(self, c, cmd, ms):
        """ボタンを押し続ける操作の再現（送信間隔ごとに同じ指令）"""
        st = None
        t_sent = time.monotonic()
        end = t_sent + ms / 1000
        while time.monotonic() < end:
            t_sent = time.monotonic()
            st = await c.request({"t": "d", "c": cmd})
            await asyncio.sleep(self.send_ms / 1000)
        return st, t_sent                               # (最後の応答, 最後に送った時刻)

    async def open_session(self):
        c = await WSClient.connect(self.host, self.port)
        hello = await c.wait_message("hello", 2.0)
        if hello is None:
            busy = await c.wait_message("busy", 0.5)
            await c.close()
            raise RuntimeError("他の端末が操縦中" if busy else "hello が届かない")
        return c, hello

    # ------------------------------------------------------------ 本体
    async def run(self):
        o = self.out
        o("=" * 64)
        o(" LineMarker 通信確認  接続先 http://%s:%d/" % (self.host, self.port))
        o(" 日時 %s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        o("=" * 64)

        # 1. 操作画面の配信
        o("\n■ 1. 操作画面（HTTP）")
        try:
            for path, word in (("/", b"LineMarker Robot"), ("/style.css", b"--bg"),
                               ("/controller.js", b"resolveDrive")):
                t0 = time.monotonic()
                code, body = await self.http_get(path)
                ms = (time.monotonic() - t0) * 1000
                self.check(code == 200 and word in body, "GET %s" % path,
                           "HTTP %d, %d バイト, %.0f ms" % (code, len(body), ms))
        except Exception as e:
            self.rec("NG", "Pico W に接続できません", str(e))
            o("\n  → PC が Wi-Fi「LineMarker」に接続されているか、Pico W のシェルに"
              "「起動完了」と接続先URLが出ているか確認してください。")
            return self.summary()

        # 2. 状態
        o("\n■ 2. ロボットの状態（/api/status）")
        st = await self.status()
        self.mode = st.get("mode")
        mode_text = {"real": "実機モード", "dry": "模擬モード(DRY_RUN)", "sim": "PC模擬環境"}.get(self.mode, self.mode)
        self.rec("INFO", "モード: %s / ファーム %s" % (mode_text, st.get("ver")))
        cfg_err = st.get("cfg_err") or []
        self.check(not cfg_err, "設定エラーなし", "; ".join(cfg_err) if cfg_err else "")
        self.rec("INFO", "サーボ: %s" % ("校正済み" if st.get("mc") else "未校正"))
        self.check(not st.get("fault"), "異常停止していない", st.get("fault") or "")
        if st.get("owner"):
            o("  他の端末が接続中です。スマホの操作画面を閉じて待っています（最大5秒）…")
            el, st = await self.wait_status(lambda s: not s.get("owner"), 5.0)
            if el is None:
                self.rec("NG", "他の端末が操縦中のため確認できません", "スマホの操作画面を閉じてください")
                return self.summary()

        motion = self.mode != "real" or self.allow_real
        if self.mode == "real":
            if not self.allow_real:
                o("\n  ★ 実機モードのため、モーター・サーボが動く確認はスキップします。"
                  "\n    （タイヤを浮かせて確認する場合は --allow-real を付けて実行）")
            elif self.confirm:
                ans = input("\n  ★ 実機モードです。モーターとサーボが動きます。\n"
                            "    タイヤを浮かせ、駆動電源遮断スイッチに手が届く状態ですか？ (yes): ")
                if ans.strip().lower() != "yes":
                    o("  中止しました。")
                    return self.summary()

        # 3. WebSocket
        o("\n■ 3. 操縦用の接続（WebSocket）")
        try:
            c, hello = await self.open_session()
        except Exception as e:
            self.rec("NG", "WebSocket 接続", str(e))
            return self.summary()
        self.send_ms = hello.get("send_ms", 100)
        self.timeout_ms = hello.get("timeout_ms", 350)
        self.check(True, "接続・hello 受信", "session %s, 送信間隔 %d ms, 停止タイムアウト %d ms"
                   % (hello.get("sid"), self.send_ms, self.timeout_ms))
        try:
            await self._ws_checks(c, motion)
        except Exception as e:
            self.rec("NG", "確認中に通信が切れました", "%s: %s" % (type(e).__name__, e))
        finally:
            try:
                if not c.closed:
                    await c.request({"t": "d", "c": "stop"})
            except Exception:
                pass
            await c.close()

        if motion:
            await self._disconnect_checks()
        return self.summary()

    async def _ws_checks(self, c, motion):
        o = self.out
        # 停止ロック（接続直後は前進を受け付けない）
        if motion:
            st = await c.request({"t": "d", "c": "fwd"})
            self.check(st.get("err") == "latched" and st.get("d") == "stop",
                       "接続直後の前進指令は停止ロックで拒否", "err=%s, 走行=%s" % (st.get("err"), st.get("d")))

        # 応答時間（停止指令を送信間隔で連続送信）
        o("\n■ 4. 応答時間（停止指令を %d ms ごとに 30 回）" % self.send_ms)
        rtts, lost = [], 0
        for _ in range(30):
            t0 = time.monotonic()
            try:
                await c.request({"t": "d", "c": "stop"}, timeout=1.0)
                rtts.append((time.monotonic() - t0) * 1000)
            except asyncio.TimeoutError:
                lost += 1
            await asyncio.sleep(max(0, self.send_ms / 1000 - (time.monotonic() - t0)))
        if rtts:
            rtts.sort()
            avg = sum(rtts) / len(rtts)
            p95 = rtts[min(len(rtts) - 1, int(len(rtts) * 0.95))]
            detail = "平均 %.0f ms / 最小 %.0f / 95%% %.0f / 最大 %.0f, 応答なし %d 回" % (
                avg, rtts[0], p95, rtts[-1], lost)
            self.check(lost == 0 and p95 < self.timeout_ms / 2, "往復時間が停止タイムアウトに対して十分短い", detail)
            if p95 >= self.timeout_ms / 2:
                o("  → 応答が遅いと走行中に止まりやすくなります。距離・障害物・電源を確認してください。")
        else:
            self.rec("NG", "応答なし", "30回すべて応答なし")
            return
        st = c.last_st
        self.check(st and st.get("armed"), "停止指令のあと走行可能（停止ロック解除）")

        # 異常な指令
        o("\n■ 5. 不正・重複した指令")
        same = c.seq
        try:
            st = await c.request({"t": "d", "c": "stop"}, seq=same)
            self.check(st.get("err") == "stale", "同じ連番の指令（重複）を無視", "err=%s" % st.get("err"))
        except asyncio.TimeoutError:
            self.rec("NG", "重複指令への応答なし")
        try:
            st = await c.request({"t": "d", "c": "stop"}, seq=1)
            self.check(st.get("err") == "stale", "古い連番の指令（遅延パケット）を無視", "err=%s" % st.get("err"))
        except asyncio.TimeoutError:
            self.rec("NG", "古い連番の指令への応答なし")
        st = await c.request({"t": "d", "c": "warp"})
        self.check(st.get("err") == "bad_cmd" and st.get("d") == "stop", "未知の指令は停止扱い",
                   "err=%s" % st.get("err"))

        # 同時操縦の禁止
        o("\n■ 6. 2台目の端末")
        try:
            c2 = await WSClient.connect(self.host, self.port)
            busy = await c2.wait_message("busy", 2.0)
            self.check(busy is not None, "操縦中は2台目の接続を拒否（busy）")
            await c2.close()
        except Exception as e:
            self.rec("NG", "2台目の接続確認", str(e))
        st = await c.request({"t": "d", "c": "stop"})
        self.check(st.get("err") is None, "1台目の操縦は継続")

        if not motion:
            self.rec("SKIP", "走行・白線・タイムアウトの確認", "実機モードのため（--allow-real で実施）")
            return

        # 走行指令
        o("\n■ 7. 走行指令（各 %d ms 押し続け → 離す）" % 400)
        for cmd in ("fwd", "back", "left", "right"):
            st, _ = await self.hold(c, cmd, 400)
            out = st.get("out", [0, 0])
            ok = st.get("d") == cmd and (_sign(out[0]), _sign(out[1])) == EXPECT_SIGN[cmd]
            self.check(ok, "%s" % LABEL[cmd], "受理=%s, 左右出力=%.2f / %.2f" % (LABEL.get(st.get("d")), out[0], out[1]))
            st = await c.request({"t": "d", "c": "stop"})
            await asyncio.sleep(0.05)
            st2 = await self.status()
            self.check(st2.get("d") == "stop" and st2.get("out") == [0, 0], "%s → 離して停止" % LABEL[cmd])
            await self.hold(c, "stop", 300)             # 正逆転の待ち時間を空ける

        # 白線
        o("\n■ 8. 白線指令")
        st = await c.request({"t": "m", "v": "on"})
        if st.get("mr"):
            self.check(st.get("err") is None and st.get("m") == "on", "白線 ON 指令を受理",
                       "パルス %s µs" % st.get("us") if st.get("us") else "（模擬：指令のみ）")
            st, _ = await self.hold(c, "fwd", 300)
            self.check(st.get("d") == "fwd" and st.get("m") == "on", "前進しながら白線 ON を維持")
            st = await c.request({"t": "m", "v": "off"})
            self.check(st.get("err") is None and st.get("m") == "off", "前進中に白線 OFF")
            st, _ = await self.hold(c, "fwd", 200)
            self.check(st.get("d") == "fwd", "白線 OFF のあとも前進を継続")
            await c.request({"t": "d", "c": "stop"})
        else:
            self.check(st.get("err") == "marker_unavailable" and st.get("m") == "off",
                       "未校正サーボは白線指令を拒否（動かさない）", "err=%s" % st.get("err"))
        await self.hold(c, "stop", 200)

        # タイムアウト
        o("\n■ 9. 通信が途絶えたときの自動停止")
        _, t_last = await self.hold(c, "fwd", 300)        # t_last: 最後に指令を送った時刻
        el, st = await self.wait_status(lambda s: s.get("d") == "stop" and not s.get("armed"), 2.0)
        if el is None:
            self.rec("NG", "指令を止めても停止しない", "状態=%s" % st)
        else:
            ms = (time.monotonic() - t_last) * 1000
            ok = (st.get("trip") == "timeout"
                  and self.timeout_ms - 50 <= ms <= self.timeout_ms + 200)
            self.check(ok, "最後の指令から自動停止", "約 %.0f ms（設定 %d ms。PC→Pico の通信遅延を含む）"
                       % (ms, self.timeout_ms))
        st = await c.request({"t": "d", "c": "fwd"})
        self.check(st.get("err") == "latched" and st.get("d") == "stop",
                   "通信回復後、前進を送り続けても再発進しない（停止ロック）")
        await self.hold(c, "stop", 200)

        # 停止ボタン
        o("\n■ 10. 赤い STOP")
        await self.hold(c, "fwd", 300)
        await c.send_raw({"t": "e", "s": c.seq + 1})
        c.seq += 1
        el, st = await self.wait_status(lambda s: s.get("d") == "stop", 1.0)
        self.check(el is not None and st.get("trip") == "estop", "STOP で即停止",
                   "約 %.0f ms" % (el * 1000) if el is not None else "")
        await self.hold(c, "stop", 200)

    async def _disconnect_checks(self):
        o = self.out
        o("\n■ 11. 切断・再接続")
        c, _ = await self.open_session()
        await c.request({"t": "d", "c": "stop"})
        await self.hold(c, "fwd", 300)
        await c.close()                                  # ブラウザを閉じた・アプリ切替の再現
        el, st = await self.wait_status(lambda s: s.get("d") == "stop" and not s.get("owner"), 2.0)
        self.check(el is not None and st.get("trip") == "disconnect", "接続が切れたら停止",
                   "約 %.0f ms" % (el * 1000) if el is not None else "状態=%s" % st)
        await asyncio.sleep(0.2)
        c, _ = await self.open_session()
        st, _ = await self.hold(c, "fwd", 400)           # 停止を送らずにいきなり前進
        st2 = await self.status()
        self.check(st.get("d") == "stop" and st2.get("out") == [0, 0],
                   "再接続後、押しっぱなしの前進では走らない")
        await c.request({"t": "d", "c": "stop"})
        await c.close()

    def summary(self):
        o = self.out
        ok = sum(1 for r in self.results if r[0] == "OK")
        ng = [r for r in self.results if r[0] == "NG"]
        skip = sum(1 for r in self.results if r[0] == "SKIP")
        o("\n" + "=" * 64)
        o(" 結果：OK %d / NG %d / スキップ %d" % (ok, len(ng), skip))
        if ng:
            for r in ng:
                o("   NG: %s  %s" % (r[1], r[2]))
        else:
            o(" 通信と安全停止は正常に動作しています（モード: %s）" % self.mode)
        if self.mode in ("dry", "real"):
            o(" ※ スマホ側の画面ロック・アプリ切替・Wi-Fi OFF は手動で確認してください（README 10章）")
        o("=" * 64)
        return not ng


def main():
    ap = argparse.ArgumentParser(description="LineMarker 通信確認ツール")
    ap.add_argument("--host", default="192.168.4.1", help="Pico W のIPアドレス（既定 192.168.4.1）")
    ap.add_argument("--port", type=int, default=80)
    ap.add_argument("--allow-real", action="store_true",
                    help="実機モードでもモーター・サーボが動く確認を行う（タイヤを浮かせること）")
    ap.add_argument("--no-save", action="store_true", help="結果をファイルに保存しない")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass

    lines = []

    def out(s):
        print(s, flush=True)
        lines.append(s)

    checker = Checker(args.host, args.port, allow_real=args.allow_real, out=out)
    try:
        ok = asyncio.run(checker.run())
    except KeyboardInterrupt:
        print("中断しました")
        return 2
    if not args.no_save:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        d = os.path.join(root, "logs")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "comm_check_%s.txt" % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print("結果を保存しました: %s" % path)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
