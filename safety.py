# 安全監視と操縦権の管理（ハードウェア・通信に依存しない純粋なロジック）
#
#  基本方針：「止める」は常に受け付け、「動かす」は条件がそろったときだけ。
#
#  ・起動直後・通信断・タイムアウト・停止ボタン・異常のあとは「停止ロック」
#    （armed=False）。スマホから一度「停止」指令が届くまで走行しない
#    → 再接続時の勝手な走行再開、遅れて届いた古い前進指令による再発進を防ぐ
#  ・指令には連番(seq)が付き、すでに受け取った番号以下の指令は無視
#  ・最後の有効な指令から COMMAND_TIMEOUT_MS 経過で停止（watchdog_check）
#    watchdog_check は通信処理とは独立したタイマーから呼ばれる
#  ・操縦できるのは1台だけ（owner）。他の端末は busy で拒否
from compat import ticks_diff, make_lock
from drive_logic import DRIVE_CMDS

# 白線装置を自動で上げる対象（MARKER_RAISE_ON_FAILSAFE=True のときのみ）
RAISE_REASONS = ("timeout", "disconnect", "estop", "fault", "takeover")


class Safety:
    def __init__(self, cfg, drive, servo):
        self.cfg = cfg
        self.drive = drive
        self.servo = servo
        self._lock = make_lock()
        self.owner = None           # 操縦中のセッション番号
        self.owner_rx_ms = 0        # 操縦端末から最後に何か届いた時刻
        self.last_valid_ms = 0      # 最後の有効な指令の時刻
        self.last_seq = -1
        self.cmd = "stop"           # 受け付けている走行指令
        self.armed = False          # False = 停止ロック中
        self.trip_reason = "boot"   # 直近の停止ロック理由
        self.fault = None           # 異常停止（電源を入れ直すまで解除しない）
        self._next_sid = 0
        self.trip_count = 0
        self.events = []            # 最近の出来事（状態表示用）

    # ------------------------------------------------------------ 内部
    def _event(self, now_ms, text):
        self.events.append((now_ms, text))
        if len(self.events) > 12:
            self.events.pop(0)
        print("[安全]", text)

    def _trip(self, reason, now_ms):
        """走行を最優先で止め、停止ロックにする"""
        self.cmd = "stop"
        was_armed = self.armed
        self.armed = False
        self.trip_reason = reason
        self.drive.hard_stop(now_ms)
        self.trip_count += 1
        if was_armed or reason in ("estop", "fault"):
            self._event(now_ms, "停止: %s" % reason)
        # 走行停止のあとで、確認済みの場合に限り白線装置を上げる
        if self.cfg.MARKER_RAISE_ON_FAILSAFE and reason in RAISE_REASONS:
            if self.servo.cmd != "off":
                self.servo.command("off")
                self._event(now_ms, "白線装置を上げる指令（%s）" % reason)

    def _accept(self, sid, seq, now_ms):
        if sid is None or sid != self.owner:
            return "not_owner"
        if not isinstance(seq, int) or isinstance(seq, bool):
            return "bad_seq"
        if seq <= self.last_seq:
            return "stale"          # 重複・古いパケット
        self.last_seq = seq
        self.owner_rx_ms = now_ms
        self.last_valid_ms = now_ms
        return None

    # ------------------------------------------------------------ 接続
    def connect(self, now_ms):
        """新しい操作画面の接続。(sid, 追い出した旧sid) を返す。
        sid が None なら他の端末が操縦中（busy）。"""
        with self._lock:
            old = self.owner
            if old is not None:
                if ticks_diff(now_ms, self.owner_rx_ms) < self.cfg.CONTROL_RELEASE_MS:
                    return None, None
                # 操縦端末が長時間無通信 → 操縦権を移す（必ず停止してから）
                self._trip("takeover", now_ms)
            elif self.armed:
                self._trip("new_session", now_ms)
            self._next_sid += 1
            self.owner = self._next_sid
            self.owner_rx_ms = now_ms
            self.last_valid_ms = now_ms
            self.last_seq = -1
            self.cmd = "stop"
            self.armed = False      # 接続直後は必ず停止ロック
            if self.trip_reason in ("boot", None):
                self.trip_reason = "connect"
            self._event(now_ms, "操縦端末が接続 (session %d)" % self.owner)
            return self.owner, old

    def disconnect(self, sid, now_ms):
        with self._lock:
            if sid is not None and sid == self.owner:
                self.owner = None
                self._trip("disconnect", now_ms)
                self._event(now_ms, "操縦端末が切断 (session %d)" % sid)

    # ------------------------------------------------------------ 指令
    def on_drive(self, sid, seq, cmd, now_ms):
        """走行指令（約100msごとに届く）。エラーコード or None を返す"""
        with self._lock:
            err = self._accept(sid, seq, now_ms)
            if err:
                return err
            if cmd not in DRIVE_CMDS:
                self.cmd = "stop"
                return "bad_cmd"
            if self.fault:
                self.cmd = "stop"
                return "fault"
            if not self.armed:
                if cmd == "stop":
                    self.armed = True           # 停止指令を確認 → 走行可能に
                    self.trip_reason = None
                    return None
                self.cmd = "stop"
                return "latched"                # 指を離すまで走らない
            self.cmd = cmd
            return None

    def on_marker(self, sid, seq, value, now_ms):
        """白線 ON/OFF 指令（走行中・停止中どちらでも可）"""
        with self._lock:
            err = self._accept(sid, seq, now_ms)
            if err:
                return err
            if self.fault:
                return "fault"
            if value not in ("on", "off"):
                return "bad_cmd"
            if not self.servo.command(value):
                return "marker_unavailable"
            self._event(now_ms, "白線指令 %s" % value.upper())
            return None

    def on_estop(self, sid, now_ms):
        """赤い停止ボタン。連番・操縦権に関係なく常に受け付ける"""
        with self._lock:
            if sid is not None and sid == self.owner:
                self.owner_rx_ms = now_ms
                self.last_valid_ms = now_ms
            self._trip("estop", now_ms)
            return None

    def set_fault(self, message, now_ms):
        with self._lock:
            if self.fault is None:
                self.fault = message
            self._trip("fault", now_ms)

    # ------------------------------------------------------------ 監視
    def watchdog_check(self, now_ms):
        """停止監視。通信処理とは独立したタイマーから WATCHDOG_PERIOD_MS ごと
        に呼ばれる。止める方向の操作しかしない。"""
        with self._lock:
            if self.armed and ticks_diff(now_ms, self.last_valid_ms) > self.cfg.COMMAND_TIMEOUT_MS:
                self._trip("timeout", now_ms)
            # 停止ロック中なのに出力が残っていたら（割り込みの競合など）再度止める
            if (not self.armed or self.fault) and self.drive.is_moving():
                self.drive.hard_stop(now_ms)

    def control_tick(self, now_ms, dt_ms):
        """制御ループ（CONTROL_PERIOD_MS ごと）"""
        self.watchdog_check(now_ms)
        with self._lock:
            if self.armed and not self.fault:
                self.drive.update(self.cmd, now_ms)
            self.servo.tick(dt_ms)

    # ------------------------------------------------------------ 表示
    def effective_cmd(self):
        if self.armed and not self.fault:
            return self.cmd
        return "stop"

    def status(self):
        l, r = self.drive.outputs()
        return {
            "d": self.effective_cmd(),
            "m": self.servo.cmd,
            "mr": self.servo.ready,
            "mc": self.servo.calibrated,
            "armed": self.armed,
            "trip": self.trip_reason,
            "fault": self.fault,
            "out": [round(l, 2), round(r, 2)],
            "us": self.servo.pulse_us(),
        }
