"""JSON Schema準拠の keiba_data.json エクスポーター。

予測済みDataFrame・バックテスト/確定戦績履歴を `schemas/keiba_data.schema.json` に
厳密準拠したJSONへ変換・検証し、`data/keiba_data.json` と `web/data/keiba_data.json` へ同期出力する。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jsonschema
import pandas as pd

from keiba_lab import __version__
from keiba_lab.features import FEATURE_COLUMNS
from keiba_lab.model import build_virtual_bets

JST = timezone(timedelta(hours=9))
RACE_TIMES = ["09:55", "10:25", "10:55", "11:25", "12:15", "12:45", "13:15", "13:50", "14:25", "15:00", "15:35", "16:10"]


def build_races_payload(
    predicted_df: pd.DataFrame,
    *,
    day_key_by_date: dict[str, str],
    qualitative_notes: dict[str, str] | None = None,
    predicted_at: str | None = None,
) -> dict[str, dict[str, Any]]:
    """予測済みDataFrameからスキーマ準拠の races マップを構築する。"""
    notes = qualitative_notes or {}
    pred_ts = predicted_at or datetime.now(JST).isoformat(timespec="seconds")
    races: dict[str, dict[str, Any]] = {}

    for _, grp in predicted_df.groupby("race_id", sort=False):
        first = grp.iloc[0]
        date_str = str(first["date"])
        day_key = day_key_by_date.get(date_str, "sun")
        venue = str(first["venue"])
        race_num = int(first["race_num"])
        ui_id = f"{day_key}-{venue}-{race_num}"

        # 印付き上位5頭を優先ソート
        mark_rank = {"◎": 0, "○": 1, "▲": 2, "△": 3, "☆": 4, "": 5}
        ordered = grp.assign(_mr=grp["mark"].map(mark_rank).fillna(5)).sort_values(["_mr", "pred_win_prob"], ascending=[True, False])
        top_rows = ordered.head(5)

        horses: list[dict[str, Any]] = []
        for _, row in top_rows.iterrows():
            horses.append(
                {
                    "waku": int(row["waku"]),
                    "num": int(row["num"]),
                    "name": str(row["horse_name"]),
                    "jockey": str(row["jockey"]),
                    "trainer": str(row["trainer"]),
                    "mark": str(row["mark"]),
                    "winProb": float(row["pred_win_prob_pct"]),
                    "odds": float(row["odds"]),
                    "ev": float(row["expected_value"]),
                    "scores": {
                        "past": int(row["score_past"]),
                        "course": int(row["score_course"]),
                        "track": int(row["score_track"]),
                        "training": int(row["score_training"]),
                    },
                }
            )

        top = horses[0]
        grade = str(first["grade"])
        is_featured = grade in ("G1", "G2", "G3", "L") or race_num == 11
        news_text = notes.get(
            ui_id,
            "【重賞・メイン定性メモ枠】無料公開記事・追い切り評価を追記するとここに反映されます。"
            if is_featured
            else "【定量モデル自動算出】過去走・コース・馬場・血統・騎手の特徴量モデルによる予測。",
        )

        start_time = (
            str(first["start_time"])
            if ("start_time" in first.index and pd.notna(first["start_time"]) and str(first["start_time"]).strip())
            else RACE_TIMES[min(max(race_num - 1, 0), len(RACE_TIMES) - 1)]
        )
        race_entry: dict[str, Any] = {
            "id": ui_id,
            "day": day_key,
            "date": date_str,
            "venue": venue,
            "raceNum": race_num,
            "name": str(first["race_name"]),
            "grade": grade,
            "surface": str(first["surface"]),
            "distance": int(first["distance"]),
            "condition": str(first["condition"]),
            "time": start_time,
            "confidence": str(first["race_confidence"]),
            "analysisMode": "定量モデル + 定性メモ枠" if is_featured else "定量モデル（LightGBM自動）",
            "predictedAt": pred_ts,
            "horses": horses,
            "rationale": {
                "past": f"◎{top['name']}は過去走スコア{top['scores']['past']}点。AI勝率{top['winProb']:.1f}%・期待値{top['ev']:.2f}で最上位評価。",
                "course": f"{venue}{first['surface']}{int(first['distance'])}mにおけるコース適性スコア{top['scores']['course']}点。",
                "track": f"馬場状態「{first['condition']}」での適性スコア{top['scores']['track']}点。",
                "pedigree": f"騎手 {top['jockey']}・調教師 {top['trainer']}・種牡馬コース実績を定量モデルに反映。",
                "news": news_text,
            },
            "bets": build_virtual_bets(horses, stake=1000),
        }
        if "netkeiba_race_id" in first.index and pd.notna(first["netkeiba_race_id"]):
            race_entry["netkeibaRaceId"] = str(first["netkeiba_race_id"])
        races[ui_id] = race_entry

    return races


def validate_and_export(
    *,
    races: dict[str, dict[str, Any]],
    history: list[dict[str, Any]],
    weekend: dict[str, Any],
    mode: str,
    trained_until: str,
    schema_path: Path,
    output_paths: list[Path],
) -> dict[str, Any]:
    """スキーマ検証を通過した keiba_data.json を出力先すべてへ書き出す。"""
    payload: dict[str, Any] = {
        "schemaVersion": "1.0.0",
        "updatedAt": datetime.now(JST).isoformat(timespec="seconds"),
        "mode": mode,
        "modelInfo": {
            "name": "LightGBM WinProb + Platt Calibrator",
            "version": __version__,
            "trainedUntil": trained_until,
            "featuresCount": len(FEATURE_COLUMNS),
        },
        "weekend": weekend,
        "races": races,
        "history": history,
    }

    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    jsonschema.validate(instance=payload, schema=schema)

    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    for out_path in output_paths:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(serialized, encoding="utf-8")

    return payload
