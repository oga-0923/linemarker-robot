----- ChatGPT引き継ぎ報告 START -----

■ 担当AI・作業日時
Claude（Anthropic, Claude Opus 5.5 / Claude Code デスクトップ）
2026-12-25 17:40（日本時間）

■ 総合進捗
ソフトウェア一式（Pico W 用 MicroPython ファームウェア、スマホ操作画面、PC模擬環境、自動テスト、README）は初版完成。
PC上の自動テスト71件はすべて成功。実機（Pico W・モーター・サーボ・スマホ実機）での確認はまだ行っていない。
初期設定は DRY_RUN=True（モーター・サーボに出力しない）、サーボは未校正（MARKER_UP_US / MARKER_DOWN_US = None）。
進捗の目安：ソフトウェア 約80%、実機適合 0%。

■ 実装完了事項
1. Wi-Fi：Pico W をアクセスポイント化（SSID「LineMarker」、パスワードは config.py）。起動時に接続先URLを表示。外部CDN不使用。
2. 通信：WebSocket（自前実装、hashlib.sha1 が無いファーム用の予備SHA-1つき）。スマホが約100msごとに連番付きの走行指令を送信。
3. 走行：前進／後退／左旋回（左停止・右正転）／右旋回（右停止・左正転）／停止。PWM速度制御、低速の初期値、左右補正、回転方向反転、上限デューティ、加速ランプ（減速・停止は即時）、正逆転時の0停止＋待ち時間（200ms）。
4. 白線：サーボ1個で ON（下ろす）／OFF（上げる）。ワンタップ、指を離しても維持、走行中・停止中とも操作可能、起動時はOFF指令、上下位置・可動限界・昇降速度を設定可能。未校正なら実機モードでもパルスを一切出さない。
5. 安全：
   - 独立タイマー（machine.Timer 20ms）で、最後の有効指令から350msで駆動出力を停止
   - 停止ロック：起動・通信断・タイムアウト・STOP・異常のあとは「停止」指令を受けるまで走行不可（再接続時の勝手な再開、遅延パケットによる再発進を防止）
   - 連番による重複・古いパケットの破棄
   - 操縦は1台だけ（2台目は busy で拒否、1台目が1.5秒無通信なら交代可）
   - 赤いSTOPは操縦権・連番に関係なく即停止。MARKER_RAISE_ON_FAILSAFE=True（実機で安全確認後）のときのみ停止後に白線装置を上げる
   - 制御ループの例外で異常停止（電源再投入まで解除しない）、main の finally で出力OFF、任意でハードウェアWDT
   - ブラウザ側：指を離す・ボタン外・pointercancel・同時入力・画面非表示・pagehide・blur・JSエラー・状態が1秒届かない → 停止／切断
6. 操作画面：横持ち基本（縦にも対応）、ダークグレー、左に大型十字キーと中央の赤STOP、右に緑「白線 ON／下ろす」と白「白線 OFF／上げる」、上部に通信状態・走行指令・白線指令・実機/模擬モード。Pointer Events で指ごとに管理、誤スクロール・ズーム・長押し選択を防止。白線は「指令」であり実位置ではない旨を表示。
7. 設定検査（config_check.py）：GPIO範囲、Pico W無線用ピン(GP23/24/25/29)禁止、ピン重複、RP2040 PWMスライスの周波数競合・同一PWM出力、値の範囲、パスワード長、サーボ校正値。エラー時はGPIOを使わない模擬モードで起動。
8. ハードウェア分離：motor.py（TB6612MotorDriver / DryRunMotorDriver）、servo.py（PwmServoOutput / DryRunServoOutput）。部品変更時は同じメソッドのクラスを追加して main.py の build_outputs() で切替。
9. PC模擬環境：Pico W と同じ制御コードを CPython で実行。操作画面＋俯瞰図（白線の軌跡）、通信遮断・例外発生・再起動のボタン。
10. ツール：tools/comm_check.py（PC を LineMarker の Wi-Fi につないで、配信・WebSocket・応答時間・停止ロック・重複/古い指令・2台目拒否・走行・白線・タイムアウト・STOP・切断・再接続を自動確認し logs/ に保存。実機モードでは --allow-real がない限り動く確認をスキップ）、tools/deploy.ps1（mpremote 一括転送）、tools/run_tests.ps1、tools/servo_calibrate.py（人が見ながら10µs刻みで上下位置を決める校正ツール）。
11. README（日本語・初心者向け）：部品表、GPIO対応表、配線図、電源構成と電流確認、MicroPython/Thonny導入、転送、スマホ接続、回転方向調整、サーボ校正、通信切断試験、トラブルシューティング、通信仕様。

■ ファイル保存先
C:\Users\2212010\OneDrive - 静岡理工科大学\M1 後期\電子機械制御工学\LineMarker\
  main.py / config.py / config_check.py / compat.py / app.py / drive_logic.py / motor.py / servo.py / safety.py / web_server.py / wifi_manager.py
  web\index.html / web\style.css / web\controller.js
  simulation\run_sim.py / simulation\sim.html
  tests\（test_drive_logic.py, test_safety.py, test_servo_config.py, test_web_integration.py, test_comm_check.py, controller.test.js, helpers.py）
  tools\（comm_check.py, deploy.ps1, run_tests.ps1, servo_calibrate.py）
  README.md / docs\HANDOVER.md
git リポジトリ（ブランチ main）を GitHub の非公開リポジトリ https://github.com/oga-0923/linemarker-robot にプッシュ済み（2026-12-25）。
参考にした既存コード：同階層の auto_tunk\pico（Pico W + TB6612FNG のラジコン。GPIO割り当てを踏襲）。

■ 起動方法
[PC模擬環境]
  cd "C:\Users\2212010\OneDrive - 静岡理工科大学\M1 後期\電子機械制御工学\LineMarker"
  python -X utf8 simulation\run_sim.py
  → ブラウザで http://127.0.0.1:8080/sim（俯瞰図つき）または http://127.0.0.1:8080/（操作画面）
[自動テスト]
  .\tools\run_tests.ps1
[Pico W]
  1) MicroPython（RPI_PICO_W の .uf2）を書き込む
  2) Thonny で11個の .py と web フォルダ（3ファイル）を Pico W のルートへ保存（または .\tools\deploy.ps1）
  3) 電源投入で main.py が自動起動。Thonny のシェルに SSID と接続先URL（通常 http://192.168.4.1/）が表示される
  4) スマホで Wi-Fi「LineMarker」に接続し、Safari / Chrome で URL を開く

■ テスト実施結果
PC（Windows 11, Python 3.10.5, Node.js 24）で実施、すべて成功：
  Python unittest 63件（走行ロジック・安全監視・サーボ・設定検査・HTTP/WebSocket結合・通信確認ツール）
  通信確認ツール（tools/comm_check.py）を PC模擬環境に実行：31項目 OK、タイムアウト停止 約360ms（3回とも）
  JavaScript 8件（入力判定・マルチタッチ）
  mpy-cross（MicroPython v1.29）で全ファイルのコンパイル成功（構文互換のみ確認）
  ブラウザ（アプリ内ブラウザ, 844×390 / 390×844）で合成ポインターイベントにより確認
項目別：
  前進／後退／左旋回／右旋回／停止 …… PCで成功
  白線ON／白線OFF …………………………… PCで成功（校正済み想定のパルス幅、未校正時は出力なし）
  走行と白線操作の同時実行（操作例①〜⑥）… PCで成功（結合テスト＋ブラウザ）
  マルチタッチ ……………………………………… PCで成功（合成イベント。実機のタッチは未検証）
  通信切断 …………………………………………… PCで成功（ソケット切断・bye・受信遮断）
  タイムアウト ……………………………………… PCで成功（350ms＋監視周期以内。模擬で約320ms）
  再接続 ……………………………………………… PCで成功（押しっぱなしでは再発進しない）
  重複命令 …………………………………………… PCで成功（同じ/古い連番を破棄）
  異常時停止 ………………………………………… PCで成功（制御例外→異常停止、不正データ無視）
  複数端末 …………………………………………… PCで成功（2台目拒否、無通信時のみ交代）

■ 実機未検証項目
- Pico W 上での起動、AP 起動、HTTP/WebSocket、machine.Timer による停止監視（MicroPython 実行時の動作は未確認。構文のみ確認済み）
- 実機での停止時間（350ms 設定の妥当性）、屋外での通信距離・遅延
- TB6612FNG・モーター・サーボの実動作、回転方向、20kHz PWM、ブレーキ／惰性停止
- サーボが 3.3V 信号で安定するか、上下位置・可動限界の実測値
- iPhone Safari / Android Chrome 実機でのマルチタッチ、画面ロック・アプリ切替・タブを閉じた時の停止
- 電源構成（電圧降下、サーボ動作時の Pico W リセット有無）、連続運転時間
- ハードウェアウォッチドッグ（USE_HW_WATCHDOG=True）
- 屋外での画面の視認性

■ 未解決事項
- モータードライバ・モーター・サーボの型番、GPIO割り当てが未確定（現在は参考構成：TB6612FNG、GP2/3/4/6/7/8/9、サーボGP15）
- サーボ未校正（MARKER_UP_US / MARKER_DOWN_US = None）。校正するまで白線装置は実機で動かない
- MARKER_RAISE_ON_FAILSAFE=False（通信断・STOP時に白線装置を自動で上げない）。安全確認後に True にするか判断が必要
- WIFI_PASSWORD が初期値（linemarker-2026）。運用前に変更が必要
- 速度・タイムアウト・加速などは初期設計値で、実機での調整が必要
- 走行の惰性・ブレーキ距離は未測定
- Android でモバイルデータ優先になる端末への対策は README の手順（モバイルデータOFF）のみ

■ 追加で必要な電子部品
（参考構成の場合。既に手元にあるものは不要）
- TB6612FNG ブレークアウト基板 ×1
- 物理的な駆動電源遮断スイッチ（定格5A以上）×1【必須】
- ヒューズ 3〜5A とホルダー ×1
- 5V DC-DC（2A以上）×1〜2（Pico W 用、サーボ専用を推奨）
- ショットキーダイオード（1N5817 等）×1（外部5V→VSYS）
- 電解コンデンサ 470µF 16V ×1〜2
- 位置制御サーボ（SG90/MG90S 等、トルク不足なら MG996R 等）×1
- 走行用バッテリー（2S LiPo 7.4V またはニッケル水素6本）と充電器
- （任意）74AHCT125 レベル変換、テスター／USB電流計

■ ユーザーへの確認事項
1. 使用するモータードライバ・モーター（電圧・停動電流）・サーボの型番
2. GPIO 割り当てを参考構成（auto_tunk と同じ GP2〜GP9、サーボ GP15）のままでよいか
3. 白線引き装置の構造（サーボの電源を切ったとき下がるか、上げ動作で引っかからないか）→ MARKER_RAISE_ON_FAILSAFE を True にしてよいか
4. バッテリーの種類・電圧
5. Wi-Fi パスワードの決定

■ 次に実施すべき作業
1. 部品の型番確定 → config.py のピン・速度を合わせる
2. 模擬モード（DRY_RUN=True）のまま Pico W に書き込み、PC を LineMarker の Wi-Fi につないで python tools\comm_check.py を実行（全項目 OK を確認、logs\ の結果を保存）。続けてスマホ実機で接続・操作画面・マルチタッチ・画面ロック時の切断を確認
3. 配線と電源（GND共通、TB6612 VCC=3.3V、遮断スイッチ、ヒューズ）を確認
4. タイヤを浮かせて DRY_RUN=False → 回転方向・旋回の確認（README 9-2）
5. tools/servo_calibrate.py でサーボ校正（README 9-4）→ MARKER_UP_US / MARKER_DOWN_US を設定
6. 通信切断試験（README 10章の表）を実施し、停止時間を記録。必要なら COMMAND_TIMEOUT_MS 等を調整
7. 床で低速走行 → LEFT_TRIM / RIGHT_TRIM で直進補正 → 屋外で白線引き試験
8. 屋外運用前に USE_HW_WATCHDOG=True とパスワード変更

----- ChatGPT引き継ぎ報告 END -----
