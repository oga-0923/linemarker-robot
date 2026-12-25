# MicroPython（Pico W）と CPython（PCの模擬環境・テスト）の差を吸収する。
# 制御ロジックは同じコードを両方で動かすため、時間・非同期・タイマーは
# 必ずこのモジュール経由で使う。
import sys
import time

IS_MICROPYTHON = sys.implementation.name == "micropython"

try:
    import asyncio
except ImportError:  # 古いMicroPython
    import uasyncio as asyncio  # noqa: F401

if hasattr(time, "ticks_ms"):
    ticks_ms = time.ticks_ms
    ticks_diff = time.ticks_diff
else:
    _T0 = time.monotonic()

    def ticks_ms():
        return int((time.monotonic() - _T0) * 1000)

    def ticks_diff(a, b):
        return a - b


async def asleep_ms(ms):
    if IS_MICROPYTHON:
        await asyncio.sleep_ms(ms)
    else:
        await asyncio.sleep(ms / 1000)


def print_exc(e):
    """例外の詳細を表示（MicroPython / CPython 両対応）"""
    try:
        if IS_MICROPYTHON:
            sys.print_exception(e)
        else:
            import traceback
            traceback.print_exception(type(e), e, e.__traceback__)
    except Exception:
        print("例外:", e)


class _NoLock:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def make_lock():
    """CPythonでは停止監視スレッドと共有するためロックを使う。
    MicroPythonのタイマー割り込み(ソフトIRQ)ではロックを取るとデッドロック
    するため、ロックなし（監視側は「止める」方向の操作だけを行う）。"""
    if IS_MICROPYTHON:
        return _NoLock()
    import threading
    return threading.Lock()


class PeriodicTimer:
    """通信処理（asyncio）から独立した周期実行。
    Pico W : machine.Timer（ソフトIRQ）。asyncioのタスクが通信待ちや
             長い処理をしていても、一定周期で呼ばれる。
    PC     : 別スレッド。"""

    def __init__(self, period_ms, callback):
        self._cb = callback
        self._timer = None
        self._stop_evt = None
        if IS_MICROPYTHON:
            from machine import Timer
            self._timer = Timer(mode=Timer.PERIODIC, period=period_ms,
                                callback=self._irq)
        else:
            import threading
            self._stop_evt = threading.Event()
            evt = self._stop_evt

            def loop():
                while not evt.wait(period_ms / 1000):
                    try:
                        callback()
                    except Exception as e:  # 監視は止めない
                        print("停止監視タイマー例外:", e)

            th = threading.Thread(target=loop, daemon=True)
            th.start()

    def _irq(self, _t):
        try:
            self._cb()
        except Exception as e:
            print("停止監視タイマー例外:", e)

    def stop(self):
        if self._timer is not None:
            self._timer.deinit()
            self._timer = None
        if self._stop_evt is not None:
            self._stop_evt.set()
