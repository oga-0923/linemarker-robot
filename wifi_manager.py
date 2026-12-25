# Pico W を Wi-Fi アクセスポイント（親機）として起動する
#   インターネット・外部ルーター不要。スマホはこのSSIDに直接つなぐ。
import time


def start_access_point(cfg, wait_ms=10000):
    import network
    try:
        import rp2
        rp2.country(cfg.WIFI_COUNTRY)
    except Exception:
        pass
    try:
        network.country(cfg.WIFI_COUNTRY)
    except Exception:
        pass

    sta = network.WLAN(network.STA_IF)
    sta.active(False)
    ap = network.WLAN(network.AP_IF)
    # MicroPython のバージョンによって引数名が違うので両方試す
    try:
        ap.config(ssid=cfg.WIFI_SSID, key=cfg.WIFI_PASSWORD)
    except Exception:
        ap.config(essid=cfg.WIFI_SSID, password=cfg.WIFI_PASSWORD)
    try:
        ap.config(channel=cfg.WIFI_CHANNEL)
    except Exception:
        pass
    ap.active(True)

    t0 = time.ticks_ms()
    while not ap.active():
        if time.ticks_diff(time.ticks_ms(), t0) > wait_ms:
            raise RuntimeError("Wi-Fi アクセスポイントを起動できません")
        time.sleep_ms(100)
    try:
        ap.config(pm=0xA11140)      # 省電力OFF（応答遅延を減らす）
    except Exception:
        pass
    ip = ap.ifconfig()[0]
    return ap, ip


def print_banner(cfg, ip, mode):
    url = "http://%s/" % ip if cfg.HTTP_PORT == 80 else "http://%s:%d/" % (ip, cfg.HTTP_PORT)
    mode_text = {"real": "実機モード（モーター・サーボを駆動します）",
                 "dry": "模擬モード（DRY_RUN。GPIOに出力しません）"}.get(mode, mode)
    print("=" * 48)
    print(" LineMarker Robot 起動完了")
    print(" Wi-Fi SSID : %s" % cfg.WIFI_SSID)
    print(" 接続先URL  : %s" % url)
    print(" モード     : %s" % mode_text)
    print(" 停止タイムアウト : %d ms" % cfg.COMMAND_TIMEOUT_MS)
    print("=" * 48)
    return url
