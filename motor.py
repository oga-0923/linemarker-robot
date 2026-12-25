# 走行モーターのドライバ層（ハードウェア依存部分）
#
#  すべてのドライバは同じ使い方ができる：
#    set(left, right)  … -1.0〜+1.0（+が前進方向）で出力
#    stop()            … 通常停止（STOP_MODE: brake / coast）
#    hard_stop()       … 安全停止。PWM=0・方向ピンLow・STBY Low（全出力OFF）
#    is_moving()       … 出力中なら True
#
#  別のモータードライバ（DRV8833、BTS7960など）に替えるときは、
#  同じメソッドを持つクラスを追加し、main.py の build_outputs() で選ぶ。

def wheel_signal(v, invert):
    """論理出力 v(-1〜1) → (IN1, IN2, duty_u16)。invert で配線の向きを補正"""
    if invert:
        v = -v
    if v > 1.0:
        v = 1.0
    elif v < -1.0:
        v = -1.0
    duty = int(abs(v) * 65535)
    if v > 0:
        return 1, 0, duty
    if v < 0:
        return 0, 1, duty
    return 0, 0, 0


class DryRunMotorDriver:
    """模擬モード：GPIOには何も出力せず、出力するはずだった値を記録する"""
    real = False

    def __init__(self, cfg, verbose=True):
        self.cfg = cfg
        self.verbose = verbose
        self.left = 0.0
        self.right = 0.0
        self.state = "standby"          # drive / brake / coast / standby
        self.signals = ((0, 0, 0), (0, 0, 0))  # 左右の (IN1, IN2, duty)
        self.hard_stop_count = 0
        self._last_log = None

    def _log(self, text):
        if self.verbose and text != self._last_log:
            print("[模擬モーター]", text)
        self._last_log = text

    def set(self, left, right):
        self.left = left
        self.right = right
        self.state = "drive"
        self.signals = (wheel_signal(left, self.cfg.LEFT_MOTOR_INVERT),
                        wheel_signal(right, self.cfg.RIGHT_MOTOR_INVERT))
        self._log("左 %+.2f  右 %+.2f" % (left, right))

    def stop(self):
        self.left = self.right = 0.0
        self.state = "brake" if self.cfg.STOP_MODE == "brake" else "coast"
        self.signals = ((0, 0, 0), (0, 0, 0))
        self._log("停止(%s)" % self.state)

    def hard_stop(self):
        self.left = self.right = 0.0
        self.state = "standby"
        self.signals = ((0, 0, 0), (0, 0, 0))
        self.hard_stop_count += 1
        self._log("安全停止（全出力OFF）")

    def is_moving(self):
        return self.left != 0 or self.right != 0

    def deinit(self):
        self.hard_stop()


class TB6612MotorDriver:
    """TB6612FNG（左右独立DCモーター）。参考構成。

    TB6612FNG 真理値表（1チャンネル分）
      IN1 IN2 PWM  → 出力
       H   L   H   正転      L   H   H   逆転
       H   H   *   短絡ブレーキ  L   L   *   停止(惰性)
       *   *   L   短絡ブレーキ  STBY=L     全出力OFF
    """
    real = True

    def __init__(self, cfg):
        from machine import Pin, PWM
        self.cfg = cfg
        # 最初に STBY を Low にしてから他のピンを設定する（起動直後の誤動作防止）
        self.stby = Pin(cfg.PIN_STBY, Pin.OUT, value=0)
        self.l_in1 = Pin(cfg.PIN_LEFT_IN1, Pin.OUT, value=0)
        self.l_in2 = Pin(cfg.PIN_LEFT_IN2, Pin.OUT, value=0)
        self.r_in1 = Pin(cfg.PIN_RIGHT_IN1, Pin.OUT, value=0)
        self.r_in2 = Pin(cfg.PIN_RIGHT_IN2, Pin.OUT, value=0)
        self.l_pwm = PWM(Pin(cfg.PIN_LEFT_PWM))
        self.l_pwm.freq(cfg.MOTOR_PWM_FREQ)
        self.l_pwm.duty_u16(0)
        self.r_pwm = PWM(Pin(cfg.PIN_RIGHT_PWM))
        self.r_pwm.freq(cfg.MOTOR_PWM_FREQ)
        self.r_pwm.duty_u16(0)
        self.left = 0.0
        self.right = 0.0
        self.state = "standby"

    def _write(self, pwm, in1, in2, v, invert):
        a, b, duty = wheel_signal(v, invert)
        if duty == 0:
            pwm.duty_u16(0)
        in1.value(a)
        in2.value(b)
        pwm.duty_u16(duty)

    def set(self, left, right):
        self.left = left
        self.right = right
        self.state = "drive"
        self.stby.value(1)
        self._write(self.l_pwm, self.l_in1, self.l_in2, left,
                    self.cfg.LEFT_MOTOR_INVERT)
        self._write(self.r_pwm, self.r_in1, self.r_in2, right,
                    self.cfg.RIGHT_MOTOR_INVERT)

    def stop(self):
        self.left = self.right = 0.0
        self.l_pwm.duty_u16(0)
        self.r_pwm.duty_u16(0)
        if self.cfg.STOP_MODE == "brake":
            v = 1          # IN1=IN2=H で短絡ブレーキ（STBY=H が必要）
            self.state = "brake"
        else:
            v = 0
            self.state = "coast"
        self.l_in1.value(v)
        self.l_in2.value(v)
        self.r_in1.value(v)
        self.r_in2.value(v)

    def hard_stop(self):
        self.left = self.right = 0.0
        self.l_pwm.duty_u16(0)
        self.r_pwm.duty_u16(0)
        self.l_in1.value(0)
        self.l_in2.value(0)
        self.r_in1.value(0)
        self.r_in2.value(0)
        self.stby.value(0)
        self.state = "standby"

    def is_moving(self):
        return self.left != 0 or self.right != 0

    def deinit(self):
        self.hard_stop()
