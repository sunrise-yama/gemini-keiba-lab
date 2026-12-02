"""週末運用CLIエントリポイント（2コマンド完結）。

1. uv run keiba-predict  … 土日全レース予想JSON生成＆レース前スナップショット保存
2. uv run keiba-settle   … 確定結果照合＆戦績JSON自動更新
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from keiba_lab.workflow import run_result_settlement, run_weekend_prediction


def _default_root() -> Path:
    return Path.cwd()


def predict_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="keiba-predict",
        description="JRA土日全レースの予想を実行し、keiba_data.json とレース前スナップショットを生成します。",
    )
    parser.add_argument("--root", type=Path, default=_default_root(), help="プロジェクトルートディレクトリ")
    parser.add_argument("--sat-date", type=str, default=None, help="対象土曜日の日付 (YYYY-MM-DD)")
    parser.add_argument("--cards-csv", type=Path, default=None, help="実出馬表CSVのパス（省略時は自動検出または検証用生成）")
    parser.add_argument(
        "--source",
        choices=["auto", "netkeiba", "demo"],
        default="auto",
        help="データ取得元: netkeiba=公開ページから実取得 / auto=CSV優先 / demo=検証用生成",
    )
    parser.add_argument("--max-races", type=int, default=None, help="netkeiba取得時の最大レース数（動作確認用）")
    parser.add_argument("--mode", choices=["live", "sample"], default="live", help="画面上部のデータモード表示")
    args = parser.parse_args(argv)

    sat_dt = date.fromisoformat(args.sat_date) if args.sat_date else None
    summary = run_weekend_prediction(
        args.root,
        sat_date=sat_dt,
        cards_csv=args.cards_csv,
        source=args.source,
        max_races=args.max_races,
        mode=args.mode,
    )
    print("=== [keiba-predict] 週末全レース予想JSON生成 完了 ===")
    print(f"対象レース数      : {summary['race_count']}R（自信度 S・A: {summary['strong_count']}R）")
    print(f"既存戦績ログ件数  : {summary['history_count']}件")
    print(f"レース前スナップ  : {summary['snapshot_path']}")
    print(f"出力更新日時      : {summary['updated_at']}")
    print("出力先            : data/keiba_data.json & web/data/keiba_data.json")


def settle_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="keiba-settle",
        description="レース前スナップショットと確定着順・払戻金を照合し、戦績JSONを自動更新します。",
    )
    parser.add_argument("--root", type=Path, default=_default_root(), help="プロジェクトルートディレクトリ")
    parser.add_argument("--snapshot", type=Path, default=None, help="照合元の予想スナップショットJSON")
    parser.add_argument("--results", type=Path, default=None, help="確定着順・払戻金JSON")
    parser.add_argument(
        "--source",
        choices=["file", "netkeiba"],
        default="file",
        help="確定結果の取得元: netkeiba=公開結果ページから実取得 / file=ローカルJSON",
    )
    parser.add_argument("--simulate", action="store_true", help="確定結果JSONがない場合にシミュレーション結果を生成して照合")
    parser.add_argument("--all-races", action="store_true", help="自信度B/Cを含む全レースを戦績ログへ反映（既定はS・Aのみ）")
    args = parser.parse_args(argv)

    summary = run_result_settlement(
        args.root,
        snapshot_path=args.snapshot,
        results_path=args.results,
        source=args.source,
        simulate=args.simulate,
        only_strong=not args.all_races,
    )
    print("=== [keiba-settle] 確定結果照合＆戦績JSON更新 完了 ===")
    print(f"照合スナップショット: {summary['snapshot_path']}")
    print(f"確定結果ファイル    : {summary['results_path']}")
    print(
        f"今節戦績            : {summary['settled_races']}R | 的中 {summary['hits']}R ({summary['hit_rate_pct']:.1f}%) "
        f"| 回収率 {summary['roi_pct']:.1f}% | 収支 {summary['profit']:+,}円"
    )
    print(f"通算戦績ログ件数    : {summary['total_history']}件")
    print("出力先              : data/keiba_data.json & web/data/keiba_data.json")
