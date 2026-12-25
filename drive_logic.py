# 走行指令 → 左右モーター出力 の計算（ハードウェアに依存しない純粋なロジック）
#   ・前進/後退/左旋回/右旋回/停止 の5指令
#   ・左右の出力補正、上限デューティ
#   ・加速はなめらかに、減速・停止は即時（停止を最優先）
#   ・正転⇔逆転の切り替えは、いったん0にして REVERSE_DWELL_MS 待ってから
from compat import ticks_diff

DRIVE_CMDS = ("stop", "fwd", "back", "left", "right")


def _clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


def _sign(v):
    return 1 if v > 0 else (-1 if v < 0 else 0)


def wheel_targets(cmd, cfg):
    """指令から左右の目標出力（-1.0〜+1.0、+が前進方向）を返す。
    回転方向の反転（配線の都合）はここでは扱わず motor.py で行う。"""
    if cmd == "fwd":
        l = r = cfg.SPEED_FORWARD
    elif cmd == "back":
        l = r = -cfg.SPEED_BACKWARD
    elif cmd == "left":       # 左旋回：左停止・右正転
        l, r = 0.0, cfg.SPEED_TURN
    elif cmd == "right":      # 右旋回：右停止・左正転
        l, r = cfg.SPEED_TURN, 0.0
    else:                     # stop / 不明な指令はすべて停止
        return 0.0, 0.0
    m = _clamp(cfg.MAX_DUTY, 0.0, 1.0)
    l = _clamp(l * cfg.LEFT_TRIM, -m, m)
    r = _clamp(r * cfg.RIGHT_TRIM, -m, m)
    return l, r


class WheelRamp:
    """片側モーターの出力変化を管理する"""

    def __init__(self, accel_per_s, reverse_dwell_ms):
        self.accel = accel_per_s
        self.dwell = reverse_dwell_ms
        self.out = 0.0
        self.last_dir = 0      # 最後に回っていた向き（+1/-1）
        self.zero_at = None    # 出力が0になった時刻

    def reset(self, now_ms):
        """即時に出力0にする"""
        if self.out != 0:
            self.last_dir = _sign(self.out)
            self.zero_at = now_ms
        self.out = 0.0

    def update(self, target, dt_ms, now_ms):
        s_out = _sign(self.out)
        s_t = _sign(target)
        # 停止・逆向きの指令 → まず即時に0（減速・停止は待たない）
        if s_t == 0 or (s_out != 0 and s_t != s_out):
            self.reset(now_ms)
            return self.out
        # 同じ向きで弱める → 即時
        if s_out != 0 and abs(target) <= abs(self.out):
            self.out = target
            return self.out
        # ここから加速。直前と逆向きに動き出す場合は待ち時間を確保
        if (s_out == 0 and self.last_dir != 0 and s_t != self.last_dir
                and self.zero_at is not None
                and ticks_diff(now_ms, self.zero_at) < self.dwell):
            return 0.0
        if self.accel <= 0:
            self.out = target
        else:
            step = self.accel * dt_ms / 1000.0
            nxt = self.out + step * s_t
            self.out = target if abs(nxt) >= abs(target) else nxt
        return self.out


class DriveController:
    """走行指令を受けてモータードライバに出力する"""

    def __init__(self, cfg, motor):
        self.cfg = cfg
        self.motor = motor
        self.left = WheelRamp(cfg.ACCEL_PER_S, cfg.REVERSE_DWELL_MS)
        self.right = WheelRamp(cfg.ACCEL_PER_S, cfg.REVERSE_DWELL_MS)
        self._last_ms = None

    def update(self, cmd, now_ms):
        if self._last_ms is None:
            dt = 0
        else:
            dt = _clamp(ticks_diff(now_ms, self._last_ms), 0, 100)
        self._last_ms = now_ms
        tl, tr = wheel_targets(cmd, self.cfg)
        ol = self.left.update(tl, dt, now_ms)
        orr = self.right.update(tr, dt, now_ms)
        if ol == 0 and orr == 0:
            self.motor.stop()
        else:
            self.motor.set(ol, orr)
        return ol, orr

    def hard_stop(self, now_ms):
        """安全停止：ランプを無視して即時に全出力OFF"""
        self.left.reset(now_ms)
        self.right.reset(now_ms)
        self._last_ms = None
        self.motor.hard_stop()

    def is_moving(self):
        return self.motor.is_moving()

    def outputs(self):
        return self.left.out, self.right.out
