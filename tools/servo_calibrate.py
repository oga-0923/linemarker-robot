# サーボ校正ツール（Pico W 上で Thonny から実行する）
#
#  ★必ず守ること
#   1. 走行モーターの電源（駆動電源スイッチ）は OFF にしておく
#   2. 最初はサーボホーン（腕）・リンクを外した状態で始める
#   3. サーボを手で押さえたり、指を機構に入れたりしない
#
#  使い方：Thonny でこのファイルを開いて ▶実行。シェルにコマンドを入力する。
#    1500   … パルス幅を直接指定（µs）。最初は 1500（中央）
#    +  -   … 10µs ずつ動かす      ++ --  … 50µs ずつ動かす
#    u      … 今の値を「上げ位置（白線OFF）」として記録
#    d      … 今の値を「下げ位置（白線ON）」として記録
#    off    … パルスを止める（サーボが脱力する）
#    q      … 終了（パルスを止める）
#  終了時に config.py へ書く値が表示される。
from machine import Pin, PWM
import config as C

# 走行モーターが動かないよう、TB6612 の STBY を最初に Low にする
Pin(C.PIN_STBY, Pin.OUT, value=0)

LIMIT_LO = C.SERVO_MIN_US
LIMIT_HI = C.SERVO_MAX_US

pwm = PWM(Pin(C.PIN_SERVO))
pwm.freq(C.SERVO_PWM_FREQ)
pwm.duty_u16(0)
cur = None
up = None
down = None


def out(us):
    global cur
    us = int(us)
    if us < LIMIT_LO or us > LIMIT_HI:
        print("可動限界 %d〜%d µs の外なので出力しません。"
              "限界を広げる場合は config.py の SERVO_MIN_US / SERVO_MAX_US を見直してください"
              % (LIMIT_LO, LIMIT_HI))
        return
    try:
        pwm.duty_ns(us * 1000)
    except AttributeError:
        pwm.duty_u16(int(us * C.SERVO_PWM_FREQ * 65535 // 1000000))
    cur = us
    print("出力: %d µs" % us)


print("=== サーボ校正ツール ===")
print("走行モーターの電源がOFFであることを確認してください。")
if input("準備ができたら yes と入力: ").strip().lower() != "yes":
    raise SystemExit
print("まず 1500 と入力して中央位置に動かし、その状態でホーンを取り付けます。")

try:
    while True:
        s = input("[%s µs] > " % (cur if cur is not None else "停止中")).strip().lower()
        if s == "q":
            break
        if s == "off":
            pwm.duty_u16(0)
            cur = None
            print("パルス停止")
        elif s in ("+", "-", "++", "--"):
            if cur is None:
                print("先に数値（例 1500）を入力してください")
                continue
            step = 50 if len(s) == 2 else 10
            out(cur + step if s[0] == "+" else cur - step)
        elif s == "u" and cur is not None:
            up = cur
            print("上げ位置(OFF) = %d µs" % up)
        elif s == "d" and cur is not None:
            down = cur
            print("下げ位置(ON)  = %d µs" % down)
        elif s.isdigit():
            n = int(s)
            if cur is not None and abs(n - cur) > 200:
                if input("%d µs 以上の大きな移動です。続けますか？ (yes): " % abs(n - cur)).strip() != "yes":
                    continue
            out(n)
        else:
            print("コマンド: 数値 / + - ++ -- / u d / off / q")
finally:
    pwm.duty_u16(0)
    print("パルスを停止しました。")
    print("---- config.py に書く値 ----")
    print("MARKER_UP_US = %s" % up)
    print("MARKER_DOWN_US = %s" % down)
