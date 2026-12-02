# GEMINI KEIBA LAB — Phase 1 アーキテクチャ＆UI設計書

## 1. ディレクトリ構成

毎週継続して改善・運用できるよう、静的サイト（`web/`）・データ契約（`schemas/`）・バックエンド（`src/`・`scripts/`）を明確に分離しています。

```text
gemini-keiba-lab/
├── web/                        # 閲覧専用Webサイト（そのままGitHub Pages公開ルートに指定可能）
│   ├── index.html              # メイン画面
│   ├── css/
│   │   └── app.css             # 金融端末風シャープUI・tabular-nums・枠番カラー
│   ├── js/
│   │   └── app.js              # JSON自動読込・勝負レース抽出・キーボード操作・Chart.js
│   ├── assets/
│   │   └── hero-horse.jpg      # ヒーロー用競走馬画像（試作HTMLから抽出）
│   └── data/
│       └── keiba_data.json     # フロントエンド自動読込用JSON（パイプラインが同期出力）
├── data/                       # バックエンド用データ領域
│   ├── keiba_data.json         # パイプライン出力マスターJSON
│   ├── predictions/            # レース前タイムスタンプ付き予想スナップショット（Phase 2〜3）
│   └── results/                # 確定着順・払戻金照合ログ（Phase 2〜3）
├── schemas/
│   └── keiba_data.schema.json  # JSON Schema (Draft 2020-12) データ契約
├── src/
│   └── keiba_lab/              # Python予測・収集・集計パッケージ（Phase 2〜3）
├── scripts/                    # 週末運用コマンド（予想生成 / 結果照合）（Phase 3）
├── cache/                      # 取得済みページのローカルキャッシュ（再取得防止）
├── models/                     # 学習済みLightGBMモデル格納
├── tests/                      # 自動テスト（pytest）
└── docs/
    └── architecture.md         # 本設計書
```

## 2. JSONデータ契約 (`keiba_data.json`)

- `schemaVersion`: `"1.0.0"`
- `updatedAt`: JST ISO8601 生成日時
- `mode`: `"sample"`（検証用サンプル）または `"live"`（Pythonパイプライン生成）
- `weekend`: 開催日（`sat`/`sun`）と各開催場の芝/ダート馬場・クッション値
- `races`: `"{day}-{venue}-{raceNum}"` をキーとした全レース予想（印・AI勝率・想定オッズ・期待値・4軸スコア・5軸根拠・仮想1,000円買い目・`predictedAt`）
  - 重賞・メインレース向けの定性メモ枠として `rationale.news` を拡張フィールドに保持
- `history`: レース前予想と確定払戻金を照合済みの戦績ログ（1R=1,000円均等換算、`stake`/`hit`/`payout`/`confidence`/`cls`/`betType`）

## 3. UI/UXブラッシュアップ方針

1. **金融データ端末風の引き締まったデザイン**:
   - ディープターフエメラルド（`#064e3b` / `#065f46`）× スレートダーク（`#0f172a`）× クリーンホワイト（`#ffffff` / `#f8fafc`）
   - すべてのオッズ・勝率・期待値・回収率・収支に `font-variant-numeric: tabular-nums` を適用し縦の桁を揃える
   - ヒーローバナーは `hero-horse.jpg` を活かしつつスリムな高さに抑え、通算ROI・的中率・仮想収支・今週対象R数を一望可能
2. **最短数秒で勝負レースへ到達する操作導線**:
   - **「今日の勝負レース」クイック抽出バー**: 全72Rから「自信度S・A」かつ/または「最高期待値 1.20以上」のレースを上部バーに一覧表示し、1クリックで即ジャンプ
   - **高速切替**: 開催日 × 開催場 × 1R〜12R の1タップ切替に加え、キーボード `←` / `→` で前後レースへ即移動
   - **高密度1レース詳細**: 4軸スコア（過去・場・馬場・調教）をミニプログレスバー付きで可視化し、根拠5軸＋仮想1,000円買い目＋JRAアプリ入力用ワンクリックコピーを最小スクロールで配置
3. **AI戦績ダッシュボードの強化**:
   - 自動判定サマリー（「使える予想屋か」の定量診断）
   - 仮想累積収支推移（折れ線）、開催場別回収率（棒）、条件別回収率（芝/ダート・馬場・クラス）、**自信度別（S/A/B/C）回収率チャート**を追加
