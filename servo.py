# 白線引き装置の昇降サーボ
#
#  ・指令は "on"（下ろす）/ "off"（上げる）の2状態。起動時の指令は "off"
#  ・MARKER_UP_US / MARKER_DOWN_US が未設定(None)または可動限界の外なら
#    「未校正」とみなし、実機モードではサーボ信号を一切出さない
#    （推測した角度で動かさないため）
#  ・センサーはないので、ここが持つのは「出している指令・パルス幅」だけで、
#    実際の機械位置ではない

class DryRunServoOutput:
    """模擬モード：パルスを出さず、出すはずだった値を記録する"""
    real = False

    def __init__(self, verbose=True):
        self.verbose = verbose
        self.us = None
        self._logged = None

    def write_us(self, us):
        if self.verbose and (self._logged is None or abs(us - self._logged) >= 100):
            print("[模擬サーボ] パルス %d µs（実際には出力していません）" % us)
            self._logged = us
        self.us = us

    def off(self):
        self.us = None

    def deinit(self):
        self.off()


class PwmServoOutput:
    """一般的なホビーサーボ（50Hz・パルス幅で位置指定）"""
    real = True

    def __init__(self, cfg):
        from machine import Pin, PWM
        self.freq = cfg.SERVO_PWM_FREQ
        self.pwm = PWM(Pin(cfg.PIN_SERVO))
        self.pwm.freq(self.freq)
        self.pwm.duty_u16(0)        # 校正前・起動直後はパルスなし
        self.us = None

    def write_us(self, us):
        us = int(us)
        try:
            self.pwm.duty_ns(us * 1000)
        except AttributeError:      # duty_ns が無い古いファーム
            self.pwm.duty_u16(int(us * self.freq * 65535 // 1000000))
        self.us = us

    def off(self):
        self.pwm.duty_u16(0)
        self.us = None

    def deinit(self):
        self.off()


def servo_calibration_errors(cfg):
    """校正値のチェック。問題があればメッセージのリストを返す（空なら校正済み）"""
    errs = []
    lo, hi = cfg.SERVO_MIN_US, cfg.SERVO_MAX_US
    up, down = cfg.MARKER_UP_US, cfg.MARKER_DOWN_US
    if up is None or down is None:
        errs.append("MARKER_UP_US / MARKER_DOWN_US が未設定（未校正）")
        return errs
    for name, v in (("MARKER_UP_US", up), ("MARKER_DOWN_US", down)):
        if not isinstance(v, int):
            errs.append("%s は整数(µs)で指定してください" % name)
        elif v < lo or v > hi:
            errs.append("%s=%s が可動限界 %d〜%d の外" % (name, v, lo, hi))
    if up == down:
        errs.append("MARKER_UP_US と MARKER_DOWN_US が同じ値")
    return errs


class MarkerServo:
    def __init__(self, cfg, output):
        self.cfg = cfg
        self.output = output
        self.cal_errors = servo_calibration_errors(cfg)
        self.calibrated = not self.cal_errors
        self.cmd = "off"            # 起動時の指令は OFF（上げる）
        self.target_us = None
        self.current_us = None

    @property
    def ready(self):
        """白線ON/OFFの指令を受け付けられるか。
        模擬モードでは未校正でも指令状態の確認だけはできる。"""
        return self.calibrated or not self.output.real

    def start(self):
        """起動時：校正済みなら上げ位置(OFF)のパルスを出す。未校正なら何もしない"""
        self.cmd = "off"
        if self.calibrated:
            self.target_us = self.cfg.MARKER_UP_US
            self.current_us = self.target_us    # 起動時は位置不明なので直接指定
            self.output.write_us(self.current_us)

    def command(self, value):
        """value: "on" / "off"。受け付けたら True"""
        if value not in ("on", "off"):
            return False
        if not self.ready:
            return False
        self.cmd = value
        if self.calibrated:
            self.target_us = (self.cfg.MARKER_DOWN_US if value == "on"
                              else self.cfg.MARKER_UP_US)
            if self.current_us is None:
                self.current_us = self.target_us
                self.output.write_us(self.current_us)
        return True

    def tick(self, dt_ms):
        """制御ループから呼ぶ。目標パルス幅へ一定速度で近づける"""
        if self.target_us is None or self.current_us is None:
            return
        if self.current_us == self.target_us:
            return
        rate = self.cfg.SERVO_SLEW_US_PER_S
        if rate <= 0:
            nxt = self.target_us
        else:
            step = max(1, int(rate * dt_ms / 1000))
            d = self.target_us - self.current_us
            if abs(d) <= step:
                nxt = self.target_us
            else:
                nxt = self.current_us + (step if d > 0 else -step)
        lo, hi = self.cfg.SERVO_MIN_US, self.cfg.SERVO_MAX_US
        nxt = lo if nxt < lo else (hi if nxt > hi else nxt)
        self.current_us = nxt
        self.output.write_us(nxt)

    def pulse_us(self):
        return self.current_us
