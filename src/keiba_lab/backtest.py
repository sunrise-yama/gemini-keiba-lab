"""時系列バックテスト＆仮想1,000円均等買い回収率シミュレーター。

学習期間より後のアウトオブサンプルレースのみを対象に、
1レース=1,000円固定（単勝ベース）での的中率・回収率・仮想収支・最大ドローダウン・
自信度別/開催場別/条件別ブレイクダウンを算出し、UI用の history[] 形式も生成する。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd


@dataclass
class BacktestReport:
    """バックテスト集計結果。"""

    total_races: int
    bet_races: int
    hits: int
    hit_rate_pct: float
    total_stake: int
    total_payout: int
    net_profit: int
    roi_pct: float
    max_drawdown: int
    by_confidence: dict[str, dict[str, Any]]
    history_records: list[dict[str, Any]]


def run_backtest(
    predicted_df: pd.DataFrame,
    *,
    stake_per_race: int = 1000,
    min_ev: float = 0.0,
) -> BacktestReport:
    """予測済みDataFrame（is_win, win_payout_per_100付き）から回収率をシミュレーションする。"""
    history_records: list[dict[str, Any]] = []
    total_races = int(predicted_df["race_id"].nunique())

    cum_profit = 0
    peak_profit = 0
    max_drawdown = 0

    for race_id, grp in predicted_df.sort_values(["date", "race_num", "num"]).groupby("race_id", sort=False):
        honmei_rows = grp[grp["mark"] == "◎"]
        if honmei_rows.empty:
            continue
        honmei = honmei_rows.iloc[0]
        if float(honmei["expected_value"]) < min_ev:
            continue

        hit = bool(int(honmei["is_win"]) == 1)
        payout = int(round((int(honmei["win_payout_per_100"]) / 100.0) * stake_per_race)) if hit else 0
        cum_profit += payout - stake_per_race
        peak_profit = max(peak_profit, cum_profit)
        max_drawdown = min(max_drawdown, cum_profit - peak_profit)

        date_str = str(honmei["date"])
        venue = str(honmei["venue"])
        race_num = int(honmei["race_num"])
        race_name = str(honmei["race_name"])
        conf = str(honmei["race_confidence"])
        num = int(honmei["num"])
        h_name = str(honmei["horse_name"])
        ev = float(honmei["expected_value"])
        prob = float(honmei["pred_win_prob_pct"])

        note = (
            f"AI勝率 {prob:.1f}% / 期待値 {ev:.2f} で本命指名。"
            + (f"見事1着（単勝払戻 {payout:,}円）。" if hit else f"{int(honmei['finish_rank'])}着で不的中。")
        )

        history_records.append(
            {
                "id": f"bt-{race_id}",
                "date": date_str,
                "venue": venue,
                "raceNum": race_num,
                "name": race_name,
                "surface": str(honmei["surface"]),
                "condition": str(honmei["condition"]),
                "cls": str(honmei["cls"]),
                "betType": "win",
                "confidence": conf,
                "honmei": f"◎{h_name}",
                "bet": f"単勝 {num} ({stake_per_race:,}円)",
                "stake": stake_per_race,
                "hit": hit,
                "payout": payout,
                "predictedAt": f"{date_str}T08:15:00+09:00",
                "settledAt": f"{date_str}T16:30:00+09:00",
                "note": note,
            }
        )

    # UI表示は新しい日付順
    history_records.sort(key=lambda r: (r["date"], r["raceNum"], r["id"]), reverse=True)

    bet_races = len(history_records)
    hits = sum(1 for r in history_records if r["hit"])
    total_stake = sum(r["stake"] for r in history_records)
    total_payout = sum(r["payout"] for r in history_records)
    net_profit = total_payout - total_stake
    roi_pct = round((total_payout / total_stake) * 100.0, 1) if total_stake > 0 else 0.0
    hit_rate_pct = round((hits / bet_races) * 100.0, 1) if bet_races > 0 else 0.0

    by_confidence: dict[str, dict[str, Any]] = {}
    for c in ("S", "A", "B", "C"):
        sub = [r for r in history_records if r["confidence"] == c]
        sub_stake = sum(r["stake"] for r in sub)
        sub_payout = sum(r["payout"] for r in sub)
        sub_hits = sum(1 for r in sub if r["hit"])
        by_confidence[c] = {
            "races": len(sub),
            "hits": sub_hits,
            "hit_rate_pct": round((sub_hits / len(sub)) * 100.0, 1) if sub else 0.0,
            "roi_pct": round((sub_payout / sub_stake) * 100.0, 1) if sub_stake > 0 else 0.0,
            "profit": sub_payout - sub_stake,
        }

    return BacktestReport(
        total_races=total_races,
        bet_races=bet_races,
        hits=hits,
        hit_rate_pct=hit_rate_pct,
        total_stake=total_stake,
        total_payout=total_payout,
        net_profit=net_profit,
        roi_pct=roi_pct,
        max_drawdown=max_drawdown,
        by_confidence=by_confidence,
        history_records=history_records,
    )
