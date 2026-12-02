"""Phase 2 最小パイプライン実行スクリプト（時系列学習・バックテスト・モデル保存）。

使い方:
  uv run python scripts/run_backtest.py
"""

from __future__ import annotations

from pathlib import Path

from keiba_lab.backtest import run_backtest
from keiba_lab.data_source import load_or_build_training_data
from keiba_lab.model import KeibaWinModel

ROOT_DIR = Path(__file__).resolve().parent.parent


def main() -> None:
    raw_csv = ROOT_DIR / "data" / "raw" / "races_history.csv"
    df = load_or_build_training_data(raw_csv if raw_csv.exists() else None, n_races=180, seed=42)

    # 時系列分割: 前半70%で学習（内部でさらに8:2で確率補正）、後半30%でアウトオブサンプル検証
    race_order = df[["date", "race_id"]].drop_duplicates().sort_values(["date", "race_id"])["race_id"].tolist()
    split_idx = int(len(race_order) * 0.70)
    train_ids = set(race_order[:split_idx])
    test_ids = set(race_order[split_idx:])

    train_df = df[df["race_id"].isin(train_ids)].copy()
    test_df = df[df["race_id"].isin(test_ids)].copy()

    model = KeibaWinModel(random_state=42)
    metrics = model.fit(train_df, calib_ratio=0.2)
    model_path = model.save(ROOT_DIR / "models" / "lgbm_win_model.pkl")

    pred_test = model.predict(test_df)
    report_all = run_backtest(pred_test, stake_per_race=1000, min_ev=0.0)
    report_ev = run_backtest(pred_test, stake_per_race=1000, min_ev=1.10)

    print("=== GEMINI KEIBA LAB Phase 2 バックテスト結果 ===")
    print(f"学習レース数: {metrics.train_races}R / 確率補正: {metrics.calib_races}R (学習基準日: {metrics.trained_until})")
    print(f"検証AUC: {metrics.val_auc:.4f} / LogLoss: {metrics.val_logloss:.4f}")
    print(f"モデル保存先: {model_path}")
    print()
    print(
        f"[全対象レース均等買い] {report_all.bet_races}R | 的中 {report_all.hits}R ({report_all.hit_rate_pct:.1f}%) "
        f"| 回収率 {report_all.roi_pct:.1f}% | 収支 {report_all.net_profit:+,}円 | 最大DD {report_all.max_drawdown:,}円"
    )
    print(
        f"[期待値1.10以上厳選]   {report_ev.bet_races}R | 的中 {report_ev.hits}R ({report_ev.hit_rate_pct:.1f}%) "
        f"| 回収率 {report_ev.roi_pct:.1f}% | 収支 {report_ev.net_profit:+,}円 | 最大DD {report_ev.max_drawdown:,}円"
    )
    print()
    print("--- 自信度別ブレイクダウン（全対象） ---")
    for conf, stat in report_all.by_confidence.items():
        print(
            f"  自信度 {conf}: {stat['races']:2d}R | 的中率 {stat['hit_rate_pct']:5.1f}% "
            f"| 回収率 {stat['roi_pct']:6.1f}% | 収支 {stat['profit']:+,}円"
        )


if __name__ == "__main__":
    main()
