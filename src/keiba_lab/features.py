"""特徴量エンジニアリング＆4軸スコア算出モジュール。

過去走・競馬場/コース適性・馬場状態・血統/騎手/調教師の生指標から、
レース内相対偏差値（z-score）や市場暗黙確率を含む学習用特徴量を生成する。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

CONDITION_CODE_MAP = {"良": 0, "稍重": 1, "重": 2, "不良": 3}

FEATURE_COLUMNS: list[str] = [
    "is_turf",
    "distance",
    "track_cond_code",
    "waku",
    "num",
    "past_avg_rank",
    "past_time_idx",
    "past_last3f_idx",
    "course_win_rate",
    "course_place_rate",
    "track_cond_place_rate",
    "sire_course_place_rate",
    "jockey_win_rate",
    "trainer_win_rate",
    "training_score",
    "distance_match_score",
    "days_since_last_race",
    "running_style_code",
    "market_implied_prob",
    "rel_time_idx",
    "rel_last3f_idx",
    "rel_course_rate",
    "rel_track_rate",
    "rel_training_score",
]


def _race_zscore(series: pd.Series, race_ids: pd.Series) -> pd.Series:
    mean = series.groupby(race_ids).transform("mean")
    std = series.groupby(race_ids).transform("std").replace(0.0, np.nan).fillna(1.0)
    return ((series - mean) / std).fillna(0.0)


def _scale_to_100(series: pd.Series, low: float, high: float) -> pd.Series:
    clipped = series.clip(low, high)
    scaled = 55.0 + ((clipped - low) / max(1e-6, high - low)) * 43.0
    return scaled.round().clip(50, 99).astype(int)


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """生レースDataFrameにモデル用特徴量とUI表示用4軸スコアを付与して返す。"""
    out = df.copy()
    out["track_cond_code"] = out["condition"].map(CONDITION_CODE_MAP).fillna(0).astype(int)

    # レース内で正規化した市場暗黙勝率（オッズの逆数）
    raw_imp = 1.0 / out["odds"].clip(lower=1.01)
    imp_sum = raw_imp.groupby(out["race_id"]).transform("sum").replace(0.0, 1.0)
    out["market_implied_prob"] = (raw_imp / imp_sum).round(5)

    # レース内相対偏差値（メンバー比較での強み）
    out["rel_time_idx"] = _race_zscore(out["past_time_idx"], out["race_id"]).round(4)
    out["rel_last3f_idx"] = _race_zscore(out["past_last3f_idx"], out["race_id"]).round(4)
    out["rel_course_rate"] = _race_zscore(out["course_place_rate"], out["race_id"]).round(4)
    out["rel_track_rate"] = _race_zscore(out["track_cond_place_rate"], out["race_id"]).round(4)
    out["rel_training_score"] = _race_zscore(out["training_score"], out["race_id"]).round(4)

    # UI表示用の4軸スコア（0〜100スケール）
    past_composite = 0.55 * out["past_time_idx"] + 0.45 * out["past_last3f_idx"]
    out["score_past"] = _scale_to_100(past_composite, 38.0, 78.0)
    out["score_course"] = _scale_to_100(out["course_place_rate"] * 0.7 + out["distance_match_score"] * 0.3, 0.20, 0.85)
    out["score_track"] = _scale_to_100(out["track_cond_place_rate"], 0.10, 0.72)
    out["score_training"] = out["training_score"].round().clip(50, 99).astype(int)

    return out
