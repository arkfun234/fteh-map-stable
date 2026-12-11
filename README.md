# FTEH × 福井 3D インタラクティブ観光ルートマップ（Stable 版）

**FTEH（福を招く福井観光計画エンジン）** の旅行推薦プラン（`Psychological V1.1` / `Sandbox` / `Live Demo`）を、**追加の商用地図・乗換 API 課金なし**でインタラクティブな 2D/3D ルートマップへ連動表示する開発・デモ用リポジトリです。

> 本リポジトリは **FTEH 3D 交互路线地图整合稳定版**，支持零云端计费的 `Sandbox` 离线样本演示（`8506`）与对接真实 BigQuery + Gemini 3.8 Flash 的 `Live Demo`（`8505`）。

---

## 主な機能（主要功能亮点）

- **AI プランテキストからの自動ルート変換**（[itinerary_map_adapter.py](student-eval-2026/src/itinerary_map_adapter.py)）
  - 時刻付き（`10:00〜12:00`）、見出し説明付き（`午前 (計画上の目安: 10:00〜12:00)`）、時間帯のみ（`午前：…` / `昼食：…` / `午後：…`）、および本文中にスポット名を含む見出しを自動で解析し、**再度の LLM 呼び出しなし**で地図へマッピングします。
  - **ハルシネーション防止**：事前検証済みの **932 観光スポット + 15 主要駅・エリア拠点**（[spot_coordinates_cache.json](student-eval-2026/data/spot_coordinates_cache.json)）と保守的に照合し、座標が見つからない地点は捏造せず **`座標未確認`** として明示します。
- **実道路ルート描画・2D/3D 切替**（[fukui_3d_route_map.html](standalone_map_demo/fukui_3d_route_map.html)）
  - **MapLibre GL JS v4.7.1** + **CARTO（昼/夜）** + **国土地理院（航空写真）** + **AWS 公開標高データ（3D 山岳地形）** + **OSRM（公開実道路ルーティング）** を使用。
- **宿泊候補のルート連結（♨ 宿レイヤー）**
  - 提案された宿泊候補から「1泊目・2泊目の宿」を指定すると、前日終点 → 宿 → 翌日出発点の動線を自動で接続し OSRM で実道路を再計算します。
- **時間・天候シミュレーション＆代替提案**
  - 出発時刻シフト（`定刻 / +1h / +2h`）や各地点の滞在時間変更（`30〜150分`）に連動し、営業時間キャッシュ（主要 15 施設：[spot_hours_cache.json](student-eval-2026/data/spot_hours_cache.json)）に基づく到着時刻のチェック（`受付間近` / `時間外` / `第2・第4水曜休館`）を表示します。
  - `☀️ 晴 / 🌧️ 雨 / ❄️ 冬` 切替により、雨天時の屋外スポットを近隣の屋内スポットへワンクリックで入れ替えできます。
- **グルメ表示・旅のしおり・大画面表示**
  - ルート沿線の飲食店表示（`🍽️ グルメ` 24 件）、印刷用「旅のしおり」＋ Google マップ用 QR コード出力。
  - Streamlit 埋め込み高さを **840px** に拡大し、地図右上の **`⛶ 全画面`**（画面 100% 展開・`Esc` で戻る）および **`↗ 別タブ`** による拡大表示に対応しています。

---

## セットアップ（環境構築・Windows PowerShell）

リポジトリ直下（`FTEH-Map-Stable`）で Python 3.11 仮想環境を作成し、依存関係をインストールします（既に `.venv` がある場合は不要です）。

```powershell
py -3.11 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r .\student-eval-2026\requirements.txt
```

---

## 起動方法（启动方式）

### 1. Sandbox モード（推奨・クラウド課金 0 円）
固定サンプル（`A′` 日帰り / `B` 日帰り / `C` 1泊2日）を使って、BigQuery・Gemini 課金なしで地図 UI の全機能をすぐ確認できます。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-MapStable.ps1 -Sandbox -Port 8506
```
ブラウザで `http://127.0.0.1:8506` を開いてください。

### 2. Live Demo モード（実際の AI 生成を使う場合）
ローカルの Google Cloud ADC 認証を使って、実際の **BigQuery + Gemini 3.8 Flash** 生成を実行します。  
※ 事前に `gcloud auth application-default login` で `fukui-tourism` プロジェクトへの読み取り権限を持つアカウントにログインしておく必要があります。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-MapStable.ps1 -LiveDemo -Port 8505
```
ブラウザで `http://127.0.0.1:8505` を開き、プロフィール入力＋12問の心理診断後に課金同意チェックを入れて生成し、下部の **`旅行ルートマップを表示（地図タイルを読み込みます）`** スイッチを ON にします（各 BigQuery 作業の最大スキャン上限は `1 GB` に設定されています）。

### 3. Offline モード（オフライン診断用）
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\Start-MapStable.ps1 -Offline -Port 8507
```

---

## 主なディレクトリ・ファイル構成（主要目录说明）

```text
.
├── Start-MapStable.ps1                     # 起動スクリプト（-Sandbox / -LiveDemo / -Offline）
├── MAP_STABLE.md                           # 安定版スナップショットメモ
├── standalone_map_demo/
│   └── fukui_3d_route_map.html             # 単体動作する 3D インタラクティブ地図テンプレート
└── student-eval-2026/
    ├── src/
    │   ├── eval_main.py                    # Streamlit メインアプリ
    │   ├── itinerary_map_adapter.py        # AI 生成テキスト → 地図構造 JSON アダプタ
    │   ├── route_map_view.py               # Streamlit 用地図コンポーネント・srcdoc 安全出力
    │   ├── live_demo_ui.py                 # Live Demo 画面（重複課金防止・地図連携）
    │   ├── hotels.json                     # 宿泊施設マスタ（116件）
    │   └── restaurants.json                # 飲食店リスト（48件、飲食店FTEH.xlsx 由来）
    ├── data/
    │   ├── spots_from_bigquery.json        # 公式観光スポット（932件）
    │   ├── spot_coordinates_cache.json     # 932スポット＋15主要駅・拠点の検証済み座標
    │   ├── spot_hours_cache.json           # 主要15施設の営業時間・定休日キャッシュ
    │   └── closed_spots.json               # 休館・廃業除外リスト
    └── tests/
        └── test_route_map.py               # 地図アダプタ・HTML生成の単体テスト
```

---

## テスト実行（单元测试）

```powershell
& .\.venv\Scripts\python.exe -m unittest discover -s .\student-eval-2026\tests -p "test_route_map.py" -v
& .\.venv\Scripts\python.exe -m unittest discover -s .\student-eval-2026\tests -p "test_sandbox_ui.py" -v
& .\.venv\Scripts\python.exe -m unittest discover -s .\student-eval-2026\tests -p "test_trip_constraints.py" -v
```

---

## 技術スタック・データと乗換案内に関する前提（透明性・注意事項）

- **地図・経路**：MapLibre GL JS v4.7.1 / CARTO ベクタータイル / 国土地理院航空写真 / AWS Terrain Tiles / OSRM（`router.project-osrm.org`）/ OpenStreetMap Nominatim
- **公共交通の乗換時刻**：OSRM は自動車・徒歩道路網の算出用であり、日本の鉄道・バスのリアルタイム時刻表データは含みません。そのため画面内では区間ごとの移動手段区分・目安時間のみを表示し、各区間の **`↗ 乗換検索`** リンク（発着座標付きの無料 Google マップ URL）から実際の当日ダイヤを確認する二層構成としています。
- **営業時間・座標**：営業時間・拝観時間は季節や臨時休館により変動するため、各公式サイトでの最新情報確認を前提としています。また、一般公開前の複数人同時アクセス環境では、公開 OSRM デモサーバーの代わりにキャッシュ付き自前 OSRM への切り替えを推奨します。
