"""LightGBM勝率予測・確率補正・期待値＆予想印算出モジュール。

- 時系列分割（過去データで学習 → 将来データで確率補正＆予測）によりデータリークを防止
- Plattスケーリング（LogisticRegression）＋レース内正規化で勝率合計=100%へ補正
- 期待値 (EV = 予測勝率 × 想定オッズ) に基づき印・自信度・仮想1,000円買い目を生成
"""

from __future__ import annotations

import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss, roc_auc_score

from keiba_lab.features import FEATURE_COLUMNS, build_features

MARKS_ORDER = ["◎", "○", "▲", "△", "☆"]


@dataclass
class TrainMetrics:
    """学習・検証時の評価メトリクス。"""

    train_races: int
    calib_races: int
    val_auc: float
    val_logloss: float
    trained_until: str


class KeibaWinModel:
    """JRA全レース勝率予測モデル（LightGBM + Platt確率補正）。"""

    def __init__(self, random_state: int = 42) -> None:
        self.random_state = random_state
        self.lgbm = lgb.LGBMClassifier(
            objective="binary",
            n_estimators=160,
            learning_rate=0.04,
            num_leaves=15,
            min_child_samples=25,
            subsample=0.85,
            colsample_bytree=0.85,
            reg_alpha=0.5,
            reg_lambda=1.0,
            random_state=random_state,
            verbose=-1,
        )
        self.calibrator = LogisticRegression(C=1.0, solver="lbfgs")
        self.trained_until: str = ""
        self.is_fitted: bool = False

    def fit(self, df_raw: pd.DataFrame, *, calib_ratio: float = 0.2) -> TrainMetrics:
        """時系列順に学習データと確率補正データへ分割して学習する。"""
        df = build_features(df_raw).sort_values(["date", "race_id", "num"]).reset_index(drop=True)
        unique_races = df["race_id"].drop_duplicates().tolist()
        split_idx = max(1, int(len(unique_races) * (1.0 - calib_ratio)))
        train_ids = set(unique_races[:split_idx])
        calib_ids = set(unique_races[split_idx:]) if split_idx < len(unique_races) else train_ids

        train_df = df[df["race_id"].isin(train_ids)]
        calib_df = df[df["race_id"].isin(calib_ids)]

        X_train = train_df[FEATURE_COLUMNS]
        y_train = train_df["is_win"].astype(int)
        self.lgbm.fit(X_train, y_train)

        # Plattキャリブレーション（生確率のロジットを補正）
        raw_calib = np.clip(self.lgbm.predict_proba(calib_df[FEATURE_COLUMNS])[:, 1], 1e-5, 1.0 - 1e-5)
        logits_calib = np.log(raw_calib / (1.0 - raw_calib)).reshape(-1, 1)
        y_calib = calib_df["is_win"].astype(int)
        self.calibrator.fit(logits_calib, y_calib)

        cal_probs = self._normalize_per_race(
            self.calibrator.predict_proba(logits_calib)[:, 1],
            calib_df["race_id"],
        )
        val_auc = float(roc_auc_score(y_calib, cal_probs)) if y_calib.nunique() > 1 else 0.5
        val_logloss = float(log_loss(y_calib, np.clip(cal_probs, 1e-5, 1.0 - 1e-5)))

        self.trained_until = str(df["date"].max())
        self.is_fitted = True

        return TrainMetrics(
            train_races=len(train_ids),
            calib_races=len(calib_ids),
            val_auc=round(val_auc, 4),
            val_logloss=round(val_logloss, 4),
            trained_until=self.trained_until,
        )

    @staticmethod
    def _normalize_per_race(probs: np.ndarray, race_ids: pd.Series) -> np.ndarray:
        s = pd.Series(probs, index=race_ids.index)
        totals = s.groupby(race_ids).transform("sum").replace(0.0, 1.0)
        return (s / totals).to_numpy()

    def predict(self, df_raw: pd.DataFrame) -> pd.DataFrame:
        """各馬の補正後勝率（%）・期待値（EV）・印・レース自信度を付与して返す。"""
        if not self.is_fitted:
            raise RuntimeError("モデルが未学習です。先に fit() を実行してください。")

        df = build_features(df_raw).copy()
        raw_probs = np.clip(self.lgbm.predict_proba(df[FEATURE_COLUMNS])[:, 1], 1e-5, 1.0 - 1e-5)
        logits = np.log(raw_probs / (1.0 - raw_probs)).reshape(-1, 1)
        cal_probs = self.calibrator.predict_proba(logits)[:, 1]
        norm_probs = self._normalize_per_race(cal_probs, df["race_id"])

        df["pred_win_prob"] = norm_probs
        df["pred_win_prob_pct"] = (norm_probs * 100.0).round(1)
        df["expected_value"] = (norm_probs * df["odds"]).round(2)

        # レース内ランキングから印（◎○▲△☆）とレース自信度（S/A/B/C）を付与
        df["mark"] = ""
        df["race_confidence"] = "C"

        for race_id, grp in df.groupby("race_id", sort=False):
            # 本命は勝率×期待値バランス（高勝率かつ妙味のある馬を優先）
            composite = grp["pred_win_prob"] * np.clip(grp["expected_value"], 0.75, 1.45)
            ranked_idx = composite.sort_values(ascending=False).index.tolist()
            for rank_pos, idx in enumerate(ranked_idx[: len(MARKS_ORDER)]):
                df.at[idx, "mark"] = MARKS_ORDER[rank_pos]

            top_idx = ranked_idx[0]
            top_prob = float(df.at[top_idx, "pred_win_prob"])
            top_ev = float(df.at[top_idx, "expected_value"])

            if top_prob >= 0.28 and top_ev >= 1.15:
                conf = "S"
            elif top_prob >= 0.22 and top_ev >= 1.10:
                conf = "A"
            elif top_prob >= 0.16 or top_ev >= 1.05:
                conf = "B"
            else:
                conf = "C"
            df.loc[grp.index, "race_confidence"] = conf

        return df

    def save(self, path: Path | str) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as f:
            pickle.dump(self, f)
        return target

    @classmethod
    def load(cls, path: Path | str) -> KeibaWinModel:
        with Path(path).open("rb") as f:
            obj = pickle.load(f)
        if not isinstance(obj, cls):
            raise TypeError(f"不正なモデルファイルです: {path}")
        return obj


def build_virtual_bets(horses_sorted: list[dict[str, Any]], stake: int = 1000) -> list[dict[str, Any]]:
    """印上位馬から仮想1,000円の推奨買い目（単勝・馬連・三連複・強気3連単1点）を自動構築する。"""
    if not horses_sorted:
        return []
    top = horses_sorted[0]
    if len(horses_sorted) == 1:
        return [
            {
                "type": "単勝",
                "combo": str(top["num"]),
                "amount": stake,
                "expectedReturn": f"{round(stake * top['odds']):,}円",
            }
        ]
    second = horses_sorted[1]
    if len(horses_sorted) == 2:
        win_amt = 500
        q_amt = stake - win_amt
        est_q = round(q_amt * (top["odds"] + second["odds"]) * 0.85)
        return [
            {
                "type": "単勝",
                "combo": str(top["num"]),
                "amount": win_amt,
                "expectedReturn": f"{round(win_amt * top['odds']):,}円",
            },
            {
                "type": "馬連",
                "combo": f"{top['num']} - {second['num']}",
                "amount": q_amt,
                "expectedReturn": f"{est_q:,}円",
            },
        ]

    third = horses_sorted[2]
    fourth = horses_sorted[3] if len(horses_sorted) >= 4 else None

    # 合計1,000円配分: 単勝300円 + 馬連200円(2点) + 三連複400円(2点 or 1点) + 強気3連単100円(1点)
    win_amt = 300
    q_amt = 200
    trio_amt = 400
    trifecta_amt = max(100, stake - (win_amt + q_amt + trio_amt))

    est_q_low = round((q_amt / 2) * (top["odds"] + second["odds"]) * 0.9)
    est_q_high = round((q_amt / 2) * (top["odds"] + third["odds"]) * 1.2)

    if fourth is not None:
        trio_combo = f"{top['num']} - {second['num']} - {third['num']}, {fourth['num']}"
        est_trio_low = round((trio_amt / 2) * (top["odds"] * second["odds"] * 0.55))
        est_trio_high = round((trio_amt / 2) * (top["odds"] * fourth["odds"] * 0.75))
        trio_ret = f"{max(400, est_trio_low):,}円〜{max(800, est_trio_high):,}円"
    else:
        trio_combo = f"{top['num']} - {second['num']} - {third['num']}"
        est_trio = round(trio_amt * (top["odds"] * second["odds"] * 0.55))
        trio_ret = f"{max(600, est_trio):,}円"

    est_trifecta = round(trifecta_amt * max(12.0, top["odds"] * second["odds"] * third["odds"] * 0.35))

    return [
        {
            "type": "単勝",
            "combo": str(top["num"]),
            "amount": win_amt,
            "expectedReturn": f"{round(win_amt * top['odds']):,}円",
        },
        {
            "type": "馬連",
            "combo": f"{top['num']} - {second['num']}, {third['num']}",
            "amount": q_amt,
            "expectedReturn": f"{est_q_low:,}円〜{est_q_high:,}円",
        },
        {
            "type": "三連複",
            "combo": trio_combo,
            "amount": trio_amt,
            "expectedReturn": trio_ret,
        },
        {
            "type": "3連単（強気1点）",
            "combo": f"{top['num']} → {second['num']} → {third['num']}",
            "amount": trifecta_amt,
            "expectedReturn": f"{est_trifecta:,}円（一撃狙い）",
        },
    ]
