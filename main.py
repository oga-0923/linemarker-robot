# LineMarker Robot メインプログラム（Raspberry Pi Pico W / MicroPython）
#   Pico W の電源を入れると自動で実行される。
#   1) 走行出力を停止状態で初期化   2) 設定チェック
#   3) Wi-Fi アクセスポイント起動    4) Web サーバー・安全監視を開始
import config as C
import config_check
from compat import asyncio, print_exc


def build_outputs(dry):
    """ハードウェア依存部分の選択。部品を替えるときはここを変更する"""
    if dry:
        from motor import DryRunMotorDriver
        from servo import DryRunServoOutput
        return DryRunMotorDriver(C), DryRunServoOutput()
    from motor import TB6612MotorDriver
    from servo import PwmServoOutput
    return TB6612MotorDriver(C), PwmServoOutput(C)


def main():
    errors, warnings = config_check.check(C)
    dry = C.DRY_RUN or bool(errors)
    motor, servo_out = build_outputs(dry)
    motor.hard_stop()                       # まず走行出力を確実にOFF

    for w in warnings:
        print("[設定注意]", w)
    for e in errors:
        print("[設定エラー]", e)
    if errors and not C.DRY_RUN:
        print("設定エラーがあるため、GPIOに出力しない模擬モードで起動します")

    from app import RobotApp
    from wifi_manager import start_access_point, print_banner
    mode = "dry" if dry else "real"
    app = RobotApp(C, motor, servo_out, mode, web_root="web",
                   config_errors=errors)
    try:
        led = None
        try:
            from machine import Pin
            led = Pin("LED", Pin.OUT)
            led.off()
        except Exception:
            pass
        ap, ip = start_access_point(C)
        print_banner(C, ip, mode)
        if led:
            led.on()                        # 点灯 = 接続受付中
        asyncio.run(app.run("0.0.0.0", C.HTTP_PORT))
    finally:
        app.shutdown()
        print("LineMarker 停止（走行出力OFF）")


try:
    main()
except KeyboardInterrupt:
    print("Ctrl+C で終了しました")
except Exception as e:
    print("致命的なエラー:")
    print_exc(e)
    # 例外で終了した場合も、ハードウェアWDTが有効ならリセットされて停止状態で再起動する
