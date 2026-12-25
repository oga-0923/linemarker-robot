# Pico W 内蔵の軽量 Web サーバー（HTTP + WebSocket）
#  ・GET /                操作画面（web/index.html）
#  ・GET /style.css, /controller.js
#  ・GET /api/status      状態確認用 JSON（デバッグ用・操縦はできない）
#  ・    /ws              WebSocket（操縦用。同時に1台だけ）
#
#  WebSocket メッセージ（JSON テキスト）
#   スマホ → Pico
#     {"t":"d","s":連番,"c":"stop|fwd|back|left|right"}  走行指令（約100msごと）
#     {"t":"m","s":連番,"v":"on|off"}                    白線指令（タップ時）
#     {"t":"e","s":連番}                                  赤い停止ボタン
#     {"t":"bye"}                                         画面を閉じる・隠す
#   Pico → スマホ
#     {"t":"hello", "sid", "mode", "send_ms", "timeout_ms", ...}  接続直後
#     {"t":"busy"}                                        他の端末が操縦中
#     {"t":"st", "a":受信した連番, "err", "d", "m", "armed", ...}  状態
import json
import struct
import binascii

from compat import asyncio, ticks_ms, ticks_diff, asleep_ms, print_exc, IS_MICROPYTHON

VERSION = "0.1.0"
WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_FRAME = 1024
MAX_HEADER_LINES = 40
STATUS_PUSH_MS = 300

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/controller.js": ("controller.js", "application/javascript; charset=utf-8"),
}


# ---------------------------------------------------------------- SHA-1
def _sha1_py(data):
    """hashlib.sha1 が無いファーム用の予備実装"""
    h = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0]
    ml = len(data) * 8
    data = bytes(data) + b"\x80"
    while len(data) % 64 != 56:
        data += b"\x00"
    data += struct.pack(">Q", ml)
    for i in range(0, len(data), 64):
        w = list(struct.unpack(">16I", data[i:i + 64]))
        for j in range(16, 80):
            x = w[j - 3] ^ w[j - 8] ^ w[j - 14] ^ w[j - 16]
            w.append(((x << 1) | (x >> 31)) & 0xFFFFFFFF)
        a, b, c, d, e = h
        for j in range(80):
            if j < 20:
                f, k = (b & c) | (~b & d), 0x5A827999
            elif j < 40:
                f, k = b ^ c ^ d, 0x6ED9EBA1
            elif j < 60:
                f, k = (b & c) | (b & d) | (c & d), 0x8F1BBCDC
            else:
                f, k = b ^ c ^ d, 0xCA62C1D6
            t = ((((a << 5) | (a >> 27)) & 0xFFFFFFFF) + (f & 0xFFFFFFFF) + e + k + w[j]) & 0xFFFFFFFF
            e, d, c, b, a = d, c, ((b << 30) | (b >> 2)) & 0xFFFFFFFF, a, t
        h = [(x + y) & 0xFFFFFFFF for x, y in zip(h, (a, b, c, d, e))]
    return struct.pack(">5I", *h)


def sha1(data):
    try:
        import hashlib
        return hashlib.sha1(data).digest()
    except Exception:
        return _sha1_py(data)


def ws_accept_key(key):
    return binascii.b2a_base64(sha1(key + WS_GUID)).strip()


# ---------------------------------------------------------------- WebSocket
def ws_frame(opcode, payload):
    n = len(payload)
    if n < 126:
        hdr = bytes([0x80 | opcode, n])
    elif n < 65536:
        hdr = bytes([0x80 | opcode, 126]) + struct.pack(">H", n)
    else:
        hdr = bytes([0x80 | opcode, 127]) + struct.pack(">Q", n)
    return hdr + payload


async def read_exact(reader, n):
    buf = b""
    while len(buf) < n:
        chunk = await reader.read(n - len(buf))
        if not chunk:
            raise EOFError("connection closed")
        buf += chunk
    return buf


async def ws_read_frame(reader):
    h = await read_exact(reader, 2)
    fin = h[0] & 0x80
    opcode = h[0] & 0x0F
    masked = h[1] & 0x80
    n = h[1] & 0x7F
    if n == 126:
        n = struct.unpack(">H", await read_exact(reader, 2))[0]
    elif n == 127:
        n = struct.unpack(">Q", await read_exact(reader, 8))[0]
    if n > MAX_FRAME:
        raise ValueError("frame too large")
    if not fin:
        raise ValueError("fragmented frame not supported")
    mask = await read_exact(reader, 4) if masked else None
    data = bytearray(await read_exact(reader, n)) if n else bytearray()
    if mask:
        for i in range(n):
            data[i] ^= mask[i & 3]
    return opcode, bytes(data)


class Conn:
    """1本の WebSocket 接続。送信は lock で直列化する"""

    def __init__(self, writer):
        self.writer = writer
        self.lock = asyncio.Lock()
        self.open = True

    async def send_raw(self, frame):
        if not self.open:
            return
        try:
            async with self.lock:
                self.writer.write(frame)
                await self.writer.drain()
        except Exception:
            self.open = False

    async def send(self, obj):
        await self.send_raw(ws_frame(0x1, json.dumps(obj).encode()))

    async def close(self):
        if self.open:
            self.open = False
            try:
                self.writer.write(ws_frame(0x8, b""))
                await self.writer.drain()
            except Exception:
                pass
        self.close_now()

    def close_now(self):
        """待たずに閉じる（finally 内で使う）"""
        self.open = False
        try:
            self.writer.close()
        except Exception:
            pass


# ---------------------------------------------------------------- サーバー
class WebServer:
    def __init__(self, cfg, safety, mode, web_root="web", extra_routes=None,
                 config_errors=None):
        self.cfg = cfg
        self.safety = safety
        self.mode = mode            # "real" / "dry" / "sim"
        self.web_root = web_root
        self.extra_routes = extra_routes or {}
        self.config_errors = config_errors or []
        self.conns = {}
        self.rx_block_until = None  # 模擬環境用：この時刻まで受信を捨てる（通信断の再現）
        self._server = None

    async def start(self, host, port):
        self._server = await asyncio.start_server(self._handle, host, port)
        return self._server

    # ---------------- HTTP
    async def _handle(self, reader, writer):
        try:
            line = await asyncio.wait_for(reader.readline(), 5)
            if not line:
                return
            parts = line.decode().split(" ")
            if len(parts) < 2:
                return
            method = parts[0]
            target = parts[1]
            path, _, query = target.partition("?")
            headers = {}
            for _ in range(MAX_HEADER_LINES):
                h = await asyncio.wait_for(reader.readline(), 5)
                if not h or h == b"\r\n":
                    break
                k, _, v = h.decode().partition(":")
                headers[k.strip().lower()] = v.strip()
            if path == "/ws" and "sec-websocket-key" in headers:
                await self._ws_session(reader, writer, headers["sec-websocket-key"])
                return
            if path in self.extra_routes:
                status, ctype, body = self.extra_routes[path](method, path, query)
                await self._send(writer, status, ctype, body)
            elif path in STATIC_FILES and method == "GET":
                name, ctype = STATIC_FILES[path]
                await self._send_file(writer, self.web_root + "/" + name, ctype)
            elif path == "/api/status":
                await self._send(writer, "200 OK", "application/json",
                                 json.dumps(self.status_doc()).encode())
            elif path == "/favicon.ico":
                await self._send(writer, "204 No Content", "text/plain", b"")
            else:
                await self._send(writer, "404 Not Found", "text/plain; charset=utf-8",
                                 "見つかりません".encode())
        except Exception as e:
            if not isinstance(e, (EOFError, OSError)):
                print("HTTPエラー:", e)
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def _send(self, writer, status, ctype, body):
        writer.write(("HTTP/1.1 %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
                      "Cache-Control: no-store\r\nConnection: close\r\n\r\n"
                      % (status, ctype, len(body))).encode())
        if body:
            writer.write(body)
        await writer.drain()

    async def _send_file(self, writer, fname, ctype):
        try:
            f = open(fname, "rb")
        except OSError:
            await self._send(writer, "404 Not Found", "text/plain", b"not found")
            return
        try:
            f.seek(0, 2)
            size = f.tell()
            f.seek(0)
            writer.write(("HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
                          "Cache-Control: no-store\r\nConnection: close\r\n\r\n"
                          % (ctype, size)).encode())
            while True:
                chunk = f.read(1024)
                if not chunk:
                    break
                writer.write(chunk)
                await writer.drain()
        finally:
            f.close()

    def status_doc(self):
        s = self.safety.status()
        s["mode"] = self.mode
        s["owner"] = self.safety.owner
        s["ver"] = VERSION
        s["cfg_err"] = self.config_errors
        s["events"] = [e[1] for e in self.safety.events]
        return s

    # ---------------- WebSocket
    def _blocked(self):
        u = self.rx_block_until
        if u is None:
            return False
        if ticks_diff(u, ticks_ms()) > 0:
            return True
        self.rx_block_until = None
        return False

    def _st(self, ack=None, err=None):
        s = self.safety.status()
        s["t"] = "st"
        s["a"] = ack
        s["err"] = err
        return s

    async def _ws_session(self, reader, writer, key):
        writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                     b"Connection: Upgrade\r\nSec-WebSocket-Accept: "
                     + ws_accept_key(key.encode()) + b"\r\n\r\n")
        await writer.drain()
        conn = Conn(writer)
        sid, old = self.safety.connect(ticks_ms())
        if sid is None:
            print("操縦中の端末があるため新しい接続を拒否")
            await conn.send({"t": "busy"})
            await conn.close()
            return
        if old in self.conns:
            await self.conns.pop(old).close()
        self.conns[sid] = conn
        c = self.cfg
        await conn.send({
            "t": "hello", "sid": sid, "mode": self.mode, "ver": VERSION,
            "send_ms": c.CLIENT_SEND_INTERVAL_MS, "timeout_ms": c.COMMAND_TIMEOUT_MS,
            "cfg_err": len(self.config_errors),
        })
        await conn.send(self._st())
        pusher = asyncio.create_task(self._status_pusher(sid, conn))
        try:
            while conn.open:
                opcode, data = await ws_read_frame(reader)
                if self._blocked():
                    continue                    # 模擬：通信断（パケット消失）
                if opcode == 0x8:               # close
                    break
                if opcode == 0x9:               # ping → pong
                    await conn.send_raw(ws_frame(0xA, data))
                    continue
                if opcode != 0x1:
                    continue
                try:
                    msg = json.loads(data)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                reply = self._dispatch(sid, msg)
                if reply is None:
                    break
                await conn.send(reply)
        except Exception as e:
            if not isinstance(e, (EOFError, OSError)) and not (
                    not IS_MICROPYTHON and isinstance(e, ConnectionError)):
                print("WebSocket終了:", e)
        finally:
            try:
                pusher.cancel()
            except Exception:
                pass
            if self.conns.get(sid) is conn:
                self.conns.pop(sid)
            self.safety.disconnect(sid, ticks_ms())     # 切断 → 停止（最優先）
            conn.close_now()

    def _dispatch(self, sid, msg):
        now = ticks_ms()
        t = msg.get("t")
        seq = msg.get("s")
        s = self.safety
        if t == "d":
            err = s.on_drive(sid, seq, msg.get("c"), now)
        elif t == "m":
            err = s.on_marker(sid, seq, msg.get("v"), now)
        elif t == "e":
            err = s.on_estop(sid, now)
        elif t == "bye":
            return None                         # 切断として扱う（→停止）
        else:
            err = "unknown"
        return self._st(seq, err)

    async def _status_pusher(self, sid, conn):
        try:
            while conn.open:
                await asleep_ms(STATUS_PUSH_MS)
                if self.safety.owner != sid:
                    await conn.close()          # 操縦権を失った
                    return
                if ticks_diff(ticks_ms(), self.safety.owner_rx_ms) > self.cfg.SESSION_IDLE_CLOSE_MS:
                    print("無通信のため接続を切断")
                    await conn.close()
                    return
                await conn.send(self._st())
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print_exc(e)
