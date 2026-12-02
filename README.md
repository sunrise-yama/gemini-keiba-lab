# GEMINI KEIBA LAB

JRA土日全レース（毎週48〜72R）の定量予想と、AIの通算戦績（的中率・回収率・仮想1,000円均等収支）を検証できる **閲覧専用Webサイト** および **ローカルPython予想・集計パイプライン** です。

- **従量課金APIなし**: すべての前処理・LightGBM予測・集計はWindows PC上のローカルPython（`uv`管理）で完結
- **自動投票なし（閲覧専用）**: 推奨買い目のワンクリックコピー機能を使い、実際の購入はJRA公式アプリ等から手動で行います
- **後出し防止の検証設計**: レース前にタイムスタンプ付き予想スナップショット（`data/predictions/`）を保存し、レース後に確定着順・払戻金と機械的に照合します

---

## ディレクトリ構成

```text
gemini-keiba-lab/
├── web/                        # 閲覧専用静的サイト（GitHub Pages公開ルート）
│   ├── index.html
│   ├── css/app.css
│   ├── js/app.js
│   ├── assets/hero-horse.jpg
│   └── data/keiba_data.json    # フロントエンド自動読込JSON
├── data/
│   ├── keiba_data.json         # パイプライン出力マスターJSON
│   ├── qualitative_notes.json  # 重賞・メイン向け定性メモ（任意追記）
│   ├── predictions/            # レース前予想スナップショット
│   └── results/                # 確定着順・払戻金JSON
├── schemas/
│   └── keiba_data.schema.json  # JSON Schema (Draft 2020-12)
├── src/keiba_lab/              # Pythonパッケージ本体
├── scripts/                    # 運用・バックテスト用スクリプト
├── models/                     # 学習済みLightGBMモデル
├── cache/                      # 取得済みHTMLのローカルキャッシュ（.gitignore対象）
└── tests/                      # pytest 自動テスト
```

---

## 初回セットアップ（Windows + `uv`）

```powershell
# 依存パッケージ＆Python仮想環境の同期
uv sync --python 3.12

# ユニット・結合テストの実行
uv run pytest -v

# 時系列バックテスト＆モデル初期学習
uv run python scripts/run_backtest.py
```

---

## 毎週の運用手順（2コマンド完結）

### 1. 土日レース前（金曜夜〜土曜朝）：全レース予想JSONの生成

1. 重賞・メインレースに追い切り評価や陣営コメントを追記したい場合は、`data/qualitative_notes.json` に `{day}-{venue}-{raceNum}` 形式でメモを記入します。
2. 予想生成コマンドを実行します（`netkeiba` 公開ページから出馬表＋過去5走をキャッシュ＆2秒間隔制御付きで取得）：

```powershell
# 本番運用: netkeiba公開ページから実レース（出馬表＋過去5走）を取得して予想
uv run keiba-predict --source netkeiba

# （オフライン検証用）デモデータで動作確認する場合
uv run keiba-predict --source demo
```

- `data/predictions/predictions_YYYY-MM-DD.json` にレース前スナップショットが保存されます。
- `data/keiba_data.json` および `web/data/keiba_data.json` がスキーマ検証付きで更新されます。

### 2. レース終了後（日曜夜）：確定結果の照合＆戦績JSONの自動更新

```powershell
# 本番運用: netkeiba公開ページから確定着順・払戻金を取得して戦績を自動更新
uv run keiba-settle --source netkeiba

# （ローカルファイル照合 / シミュレーションテスト用）
uv run keiba-settle --simulate
```

- 自信度S・Aレース（`--all-races` 指定時は全レース）の仮想1,000円収支が自動集計され、`history[]` へ重複なく追記されます。

### 3. ローカルブラウザでの確認

```powershell
uv run python -m http.server 8765 --directory web
```

ブラウザで `http://127.0.0.1:8765/` を開いて確認できます。
画面上では **「今日の勝負レース」クイック抽出バー** からの1クリックジャンプや、キーボード **`←` / `→` キー** での高速レース切替が可能です。

---

## GitHub Pages 公開手順（無料静的ホスティング）

`.github/workflows/deploy-pages.yml` を同梱済みです。

1. GitHub上でリポジトリを作成し、本フォルダを `main` ブランチへプッシュします。
   ```powershell
   git init
   git add .
   git commit -m "Initial commit: GEMINI KEIBA LAB"
   git branch -M main
   git remote add origin https://github.com/<あなたのユーザー名>/gemini-keiba-lab.git
   git push -u origin main
   ```
2. GitHubリポジトリの **Settings → Pages → Build and deployment → Source** で **GitHub Actions** を選択します。
3. 以降、週末に `uv run keiba-predict` や `uv run keiba-settle` を実行して `web/data/keiba_data.json` をコミット＆プッシュするだけで、数分以内にサイトが自動更新されます。
   ```powershell
   git add web/data/keiba_data.json data/keiba_data.json data/predictions/ data/results/
   git commit -m "Update weekend predictions and settled stats"
   git push
   ```
