# 設定ファイルの検査。起動時（Pico W）とテスト（PC）の両方で使う。
#   check(cfg) → (errors, warnings)
#   errors が1つでもあれば main.py は GPIO を使わない模擬モードで起動する。
from servo import servo_calibration_errors

WIFI_RESERVED_PINS = (23, 24, 25, 29)   # Pico W の無線チップ用
MOTOR_PIN_NAMES = ("PIN_LEFT_PWM", "PIN_LEFT_IN1", "PIN_LEFT_IN2",
                   "PIN_RIGHT_PWM", "PIN_RIGHT_IN1", "PIN_RIGHT_IN2",
                   "PIN_STBY")


def pwm_slice(gpio):
    """RP2040: GPn のPWMスライス番号"""
    return (gpio >> 1) & 7


def pwm_channel(gpio):
    return "B" if gpio & 1 else "A"


def _num(cfg, name, lo, hi, errors):
    v = getattr(cfg, name, None)
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        errors.append("%s が数値ではありません" % name)
        return None
    if v < lo or v > hi:
        errors.append("%s=%s は %s〜%s の範囲にしてください" % (name, v, lo, hi))
    return v


def check(cfg):
    errors = []
    warnings = []

    # ---- GPIO ----
    pins = {}
    for name in MOTOR_PIN_NAMES + ("PIN_SERVO",):
        g = getattr(cfg, name, None)
        if not isinstance(g, int) or isinstance(g, bool):
            errors.append("%s がGP番号(整数)ではありません" % name)
            continue
        if g < 0 or g > 28:
            errors.append("%s=GP%d は使えません（GP0〜GP28）" % (name, g))
        if g in WIFI_RESERVED_PINS:
            errors.append("%s=GP%d は Pico W の無線チップ用で使えません" % (name, g))
        if g in pins:
            errors.append("%s と %s が同じ GP%d です" % (pins[g], name, g))
        pins[g] = name

    # ---- PWMスライスの周波数競合 ----
    pwm_pins = []
    for name in ("PIN_LEFT_PWM", "PIN_RIGHT_PWM"):
        g = getattr(cfg, name, None)
        if isinstance(g, int):
            pwm_pins.append((name, g, cfg.MOTOR_PWM_FREQ))
    g = getattr(cfg, "PIN_SERVO", None)
    if isinstance(g, int):
        pwm_pins.append(("PIN_SERVO", g, cfg.SERVO_PWM_FREQ))
    seen_slice = {}
    seen_out = {}
    for name, g, freq in pwm_pins:
        s = pwm_slice(g)
        out = (s, pwm_channel(g))
        if out in seen_out:
            errors.append("%s(GP%d) と %s は同じPWM出力(スライス%d %s)で、"
                          "同じ信号になってしまいます" % (name, g, seen_out[out], s, out[1]))
        seen_out[out] = name
        if s in seen_slice and seen_slice[s][1] != freq:
            errors.append("%s(GP%d, %dHz) と %s(%dHz) が同じPWMスライス%d で"
                          "周波数が競合します。別スライスのピンにしてください"
                          % (name, g, freq, seen_slice[s][0], seen_slice[s][1], s))
        seen_slice.setdefault(s, (name, freq))

    # ---- モーター ----
    _num(cfg, "MOTOR_PWM_FREQ", 100, 100000, errors)
    for name in ("SPEED_FORWARD", "SPEED_BACKWARD", "SPEED_TURN", "MAX_DUTY"):
        _num(cfg, name, 0.0, 1.0, errors)
    for name in ("LEFT_TRIM", "RIGHT_TRIM"):
        _num(cfg, name, 0.0, 1.5, errors)
    _num(cfg, "ACCEL_PER_S", 0.0, 100.0, errors)
    _num(cfg, "REVERSE_DWELL_MS", 0, 5000, errors)
    if getattr(cfg, "STOP_MODE", None) not in ("brake", "coast"):
        errors.append('STOP_MODE は "brake" か "coast" にしてください')
    for name in ("LEFT_MOTOR_INVERT", "RIGHT_MOTOR_INVERT", "DRY_RUN",
                 "MARKER_RAISE_ON_FAILSAFE", "USE_HW_WATCHDOG"):
        if not isinstance(getattr(cfg, name, None), bool):
            errors.append("%s は True か False にしてください" % name)
    if isinstance(cfg.MAX_DUTY, (int, float)):
        for name in ("SPEED_FORWARD", "SPEED_BACKWARD", "SPEED_TURN"):
            v = getattr(cfg, name, 0)
            if isinstance(v, (int, float)) and v > cfg.MAX_DUTY:
                warnings.append("%s=%s は MAX_DUTY=%s で頭打ちになります"
                                % (name, v, cfg.MAX_DUTY))

    # ---- 通信・安全 ----
    send = _num(cfg, "CLIENT_SEND_INTERVAL_MS", 20, 1000, errors)
    tout = _num(cfg, "COMMAND_TIMEOUT_MS", 50, 5000, errors)
    wdp = _num(cfg, "WATCHDOG_PERIOD_MS", 5, 200, errors)
    _num(cfg, "CONTROL_PERIOD_MS", 5, 200, errors)
    _num(cfg, "CONTROL_RELEASE_MS", 200, 60000, errors)
    _num(cfg, "SESSION_IDLE_CLOSE_MS", 500, 60000, errors)
    _num(cfg, "HW_WATCHDOG_MS", 500, 8000, errors)
    if send and tout and tout < send * 2:
        warnings.append("COMMAND_TIMEOUT_MS は送信間隔の2倍以上を推奨"
                        "（電波が少し乱れただけで止まりやすくなります）")
    if wdp and tout and wdp * 3 > tout:
        warnings.append("WATCHDOG_PERIOD_MS が長すぎて停止が遅れます")

    # ---- Wi-Fi ----
    pw = getattr(cfg, "WIFI_PASSWORD", "")
    if not isinstance(pw, str) or not (8 <= len(pw) <= 63):
        errors.append("WIFI_PASSWORD は 8〜63 文字にしてください")
    ssid = getattr(cfg, "WIFI_SSID", "")
    if not isinstance(ssid, str) or not (1 <= len(ssid) <= 32):
        errors.append("WIFI_SSID は 1〜32 文字にしてください")
    _num(cfg, "WIFI_CHANNEL", 1, 13, errors)

    # ---- サーボ ----
    lo = _num(cfg, "SERVO_MIN_US", 400, 2600, errors)
    hi = _num(cfg, "SERVO_MAX_US", 400, 2600, errors)
    _num(cfg, "SERVO_PWM_FREQ", 40, 400, errors)
    _num(cfg, "SERVO_SLEW_US_PER_S", 0, 100000, errors)
    if lo is not None and hi is not None and lo >= hi:
        errors.append("SERVO_MIN_US は SERVO_MAX_US より小さくしてください")
    cal = servo_calibration_errors(cfg)
    if cal:
        if cfg.MARKER_UP_US is None or cfg.MARKER_DOWN_US is None:
            warnings.append("サーボ未校正：実機モードでも白線装置は動きません"
                            "（README「サーボの校正」参照）")
        else:
            errors.extend(cal)
    if not cfg.MARKER_RAISE_ON_FAILSAFE:
        warnings.append("MARKER_RAISE_ON_FAILSAFE=False：通信断・停止ボタンで"
                        "白線装置は自動では上がりません")
    if pw == "linemarker-2026":
        warnings.append("WIFI_PASSWORD が初期値のままです。変更してください")
    return errors, warnings
