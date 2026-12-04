"""Phase 3 週末運用ワークフロー（予想JSON生成 ＆ 確定結果照合・戦績更新）。

2コマンド運用の中核ロジック:
1. run_weekend_prediction():
   - 学習済みLightGBMモデルで土日全レース（最大72R）を予想
   - data/qualitative_notes.json の重賞・メイン定性メモを反映
   - レース前タイムスタンプ付きスナップショットを data/predictions/ へ保存
   - data/keiba_data.json & web/data/keiba_data.json をスキーマ検証付きで出力
2. run_result_settlement():
   - data/predictions/ のレース前スナップショットと data/results/ の確定着順・払戻金を照合
   - 的中率・回収率・仮想収支（1R=1,000円均等）を自動集計し history[] へ重複なく追記
   - data/keiba_data.json & web/data/keiba_data.json を更新
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from keiba_lab.data_source import (
    CONDITIONS,
    HORSE_PREFIXES,
    HORSE_SUFFIXES,
    JOCKEYS,
    TRAINERS,
    load_or_build_training_data,
)
from keiba_lab.exporter import build_races_payload, validate_and_export
from keiba_lab.model import KeibaWinModel
from keiba_lab.netkeiba_client import NetkeibaClient

JST = timezone(timedelta(hours=9))
DEFAULT_VENUES = [
    {"name": "東京", "turfCondition": "良", "dirtCondition": "良", "cushion": "9.4（標準）"},
    {"name": "京都", "turfCondition": "良", "dirtCondition": "稍重", "cushion": "9.1（標準）"},
    {"name": "新潟", "turfCondition": "稍重", "dirtCondition": "重", "cushion": "8.7（やや軟）"},
]
CLASS_BY_RACE_NUM = {
    1: "2歳未勝利", 2: "2歳未勝利", 3: "3歳以上1勝クラス", 4: "新馬戦",
    5: "新馬戦", 6: "3歳以上1勝クラス", 7: "3歳以上1勝クラス", 8: "3歳以上2勝クラス",
    9: "特別戦", 10: "準メイン特別", 11: "メインレース", 12: "最終・2勝クラス",
}


def resolve_weekend_dates(anchor: date | None = None) -> tuple[date, date]:
    """指定日（省略時は今日）から直近の土曜・日曜の日付ペアを返す。"""
    base = anchor or datetime.now(JST).date()
    weekday = base.weekday()  # Mon=0 .. Sat=5, Sun=6
    if weekday == 5:
        sat = base
    elif weekday == 6:
        sat = base - timedelta(days=1)
    else:
        sat = base + timedelta(days=(5 - weekday))
    return sat, sat + timedelta(days=1)


def generate_weekend_cards_df(sat_date: date, sun_date: date, seed: int = 2026) -> pd.DataFrame:
    """実出馬表CSVがない場合に土日全72レース（3場×12R×2日）の検証用出馬表を生成する。"""
    rng = np.random.default_rng(seed)
    rows: list[dict[str, Any]] = []
    days = [("sat", sat_date), ("sun", sun_date)]

    for d_idx, (day_key, d_obj) in enumerate(days):
        for v_idx, v_meta in enumerate(DEFAULT_VENUES):
            venue = v_meta["name"]
            for r_num in range(1, 13):
                race_id = f"{d_obj.strftime('%Y%m%d')}-{venue}-{r_num:02d}"
                is_turf = int(rng.random() > 0.44)
                surface = "芝" if is_turf else "ダート"
                condition = v_meta["turfCondition"] if is_turf else v_meta["dirtCondition"]
                distance = int(
                    rng.choice([1200, 1400, 1600, 1800, 2000, 2400] if is_turf else [1200, 1400, 1700, 1800])
                )
                if r_num == 11 and day_key == "sun" and venue == "東京":
                    grade, cls, race_name = "G1", "重賞", "ジャパンカップ"
                    surface, distance, is_turf = "芝", 2400, 1
                elif r_num == 11 and day_key == "sun" and venue == "京都":
                    grade, cls, race_name = "G3", "重賞", "京阪杯"
                    surface, distance, is_turf = "芝", 1200, 1
                elif r_num == 11 and day_key == "sat" and venue == "京都":
                    grade, cls, race_name = "G3", "重賞", "京都2歳ステークス"
                    surface, distance, is_turf = "芝", 2000, 1
                elif r_num == 11:
                    grade, cls, race_name = "L", "特別", f"{venue}ステークス"
                elif r_num >= 9:
                    grade, cls, race_name = "特別", "特別", f"{venue}{CLASS_BY_RACE_NUM[r_num]}"
                else:
                    grade, cls, race_name = "平場", "平場", CLASS_BY_RACE_NUM[r_num]

                n_h = 12
                past_time_idx = rng.normal(56.0, 9.5, size=n_h).clip(32.0, 88.0)
                past_last3f_idx = rng.normal(55.0, 8.5, size=n_h).clip(32.0, 88.0)
                past_avg_rank = (10.8 - (past_time_idx - 35.0) * 0.14 + rng.normal(0, 1.4, size=n_h)).clip(1.2, 14.0)
                course_win_rate = rng.beta(2.0, 8.5, size=n_h)
                course_place_rate = (course_win_rate * 2.2 + rng.beta(1.8, 5.0, size=n_h) * 0.35).clip(0.06, 0.88)
                track_cond_place_rate = rng.beta(2.5, 5.2, size=n_h)
                sire_course_place_rate = rng.beta(3.0, 7.0, size=n_h)
                training_score = rng.normal(77.0, 9.0, size=n_h).clip(52.0, 98.0)
                distance_match = rng.uniform(0.58, 1.0, size=n_h)
                days_since_last = rng.integers(14, 120, size=n_h)
                running_style = rng.integers(1, 5, size=n_h)
                jockey_indices = rng.integers(0, len(JOCKEYS), size=n_h)
                trainer_indices = rng.integers(0, len(TRAINERS), size=n_h)
                jockey_rates = np.array([JOCKEYS[i][1] for i in jockey_indices])
                trainer_rates = np.array([TRAINERS[i][1] for i in trainer_indices])

                mkt_strength = (
                    0.065 * (past_time_idx - 56.0)
                    + 0.032 * (past_last3f_idx - 55.0)
                    + 1.0 * (course_place_rate - 0.30)
                    + 4.0 * (jockey_rates - 0.13)
                    + rng.normal(0.0, 0.35, size=n_h)
                )
                exp_m = np.exp(mkt_strength - np.max(mkt_strength))
                mkt_p = exp_m / exp_m.sum()
                odds = np.round((0.80 / np.clip(mkt_p, 0.015, 0.62)), 1).clip(1.5, 75.0)

                used_names: set[str] = set()
                for i in range(n_h):
                    h_name = f"{HORSE_PREFIXES[(d_idx * 37 + v_idx * 13 + r_num + i) % len(HORSE_PREFIXES)]}{HORSE_SUFFIXES[(r_num * 3 + i) % len(HORSE_SUFFIXES)]}"
                    if h_name in used_names:
                        h_name = f"{h_name}{i + 1}"
                    used_names.add(h_name)
                    num = i + 1
                    waku = min(8, (num + 1) // 2)
                    j_name, j_rate = JOCKEYS[jockey_indices[i]]
                    t_name, t_rate = TRAINERS[trainer_indices[i]]
                    rows.append(
                        {
                            "race_id": race_id,
                            "date": d_obj.isoformat(),
                            "venue": venue,
                            "race_num": r_num,
                            "race_name": race_name,
                            "grade": grade,
                            "cls": cls,
                            "surface": surface,
                            "is_turf": is_turf,
                            "distance": distance,
                            "condition": condition,
                            "waku": waku,
                            "num": num,
                            "horse_name": h_name,
                            "jockey": j_name,
                            "trainer": t_name,
                            "odds": float(odds[i]),
                            "past_avg_rank": round(float(past_avg_rank[i]), 2),
                            "past_time_idx": round(float(past_time_idx[i]), 1),
                            "past_last3f_idx": round(float(past_last3f_idx[i]), 1),
                            "course_win_rate": round(float(course_win_rate[i]), 4),
                            "course_place_rate": round(float(course_place_rate[i]), 4),
                            "track_cond_place_rate": round(float(track_cond_place_rate[i]), 4),
                            "sire_course_place_rate": round(float(sire_course_place_rate[i]), 4),
                            "jockey_win_rate": round(float(j_rate), 4),
                            "trainer_win_rate": round(float(t_rate), 4),
                            "training_score": round(float(training_score[i]), 1),
                            "distance_match_score": round(float(distance_match[i]), 3),
                            "days_since_last_race": int(days_since_last[i]),
                            "running_style_code": int(running_style[i]),
                        }
                    )
    return pd.DataFrame(rows)


def _load_existing_history(data_json_path: Path) -> list[dict[str, Any]]:
    if not data_json_path.exists():
        return []
    try:
        parsed = json.loads(data_json_path.read_text(encoding="utf-8"))
        hist = parsed.get("history", [])
        return hist if isinstance(hist, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _load_qualitative_notes(notes_path: Path) -> dict[str, str]:
    if not notes_path.exists():
        return {}
    try:
        raw = json.loads(notes_path.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in raw.items() if not str(k).startswith("_")}
    except (json.JSONDecodeError, OSError):
        return {}


def _build_venues_meta_from_df(df: pd.DataFrame) -> list[dict[str, str]]:
    """DataFrameに含まれる開催場ごとに芝/ダートの馬場状態メタ情報を構築する。"""
    venues: list[dict[str, str]] = []
    for venue in df["venue"].drop_duplicates().tolist():
        sub = df[df["venue"] == venue]
        turf_sub = sub[sub["surface"] == "芝"]
        dirt_sub = sub[sub["surface"] == "ダート"]
        turf_c = str(turf_sub["condition"].iloc[0]) if not turf_sub.empty else "良"
        dirt_c = str(dirt_sub["condition"].iloc[0]) if not dirt_sub.empty else "良"
        venues.append(
            {
                "name": str(venue),
                "turfCondition": turf_c,
                "dirtCondition": dirt_c,
                "cushion": "取得値なし（公開情報）",
            }
        )
    return venues or DEFAULT_VENUES


def run_weekend_prediction(
    root_dir: Path,
    *,
    sat_date: date | None = None,
    cards_csv: Path | None = None,
    source: str = "auto",
    max_races: int | None = None,
    mode: str = "live",
    netkeiba_client: NetkeibaClient | None = None,
) -> dict[str, Any]:
    """週末の全レース予想を実行し、タイムスタンプ付きスナップショットと keiba_data.json を出力する。"""
    sat, sun = resolve_weekend_dates(sat_date)
    model_path = root_dir / "models" / "lgbm_win_model.pkl"
    if model_path.exists():
        model = KeibaWinModel.load(model_path)
    else:
        hist_csv = root_dir / "data" / "raw" / "races_history.csv"
        train_df = load_or_build_training_data(hist_csv if hist_csv.exists() else None, n_races=180, seed=42)
        model = KeibaWinModel(random_state=42)
        model.fit(train_df, calib_ratio=0.2)
        model.save(model_path)

    if source == "netkeiba":
        client = netkeiba_client or NetkeibaClient(cache_dir=root_dir / "cache" / "netkeiba")
        try:
            cards_df = client.fetch_weekend_cards(sat, sun, max_races=max_races)
        finally:
            if netkeiba_client is None:
                client.close()
        if cards_df.empty:
            raise RuntimeError(
                f"netkeibaから {sat.isoformat()}〜{sun.isoformat()} の出馬表を取得できませんでした（開催日・ネットワークを確認してください）。"
            )
        raw_dir = root_dir / "data" / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        cards_df.to_csv(raw_dir / f"weekend_cards_{sat.isoformat()}.csv", index=False, encoding="utf-8-sig")
    elif cards_csv is not None and cards_csv.exists():
        cards_df = pd.read_csv(cards_csv)
    elif source == "auto" and (root_dir / "data" / "raw" / "weekend_cards.csv").exists():
        cards_df = pd.read_csv(root_dir / "data" / "raw" / "weekend_cards.csv")
    else:
        cards_df = generate_weekend_cards_df(sat, sun)

    predicted_df = model.predict(cards_df)
    predicted_at = datetime.now(JST).isoformat(timespec="seconds")

    unique_dates = sorted(predicted_df["date"].astype(str).unique().tolist())
    if len(unique_dates) >= 2:
        sat_str, sun_str = unique_dates[0], unique_dates[-1]
    else:
        sat_str, sun_str = sat.isoformat(), sun.isoformat()
    day_map = {sat_str: "sat", sun_str: "sun"}

    notes = _load_qualitative_notes(root_dir / "data" / "qualitative_notes.json")
    races_payload = build_races_payload(
        predicted_df,
        day_key_by_date=day_map,
        qualitative_notes=notes,
        predicted_at=predicted_at,
    )

    venues_meta = _build_venues_meta_from_df(predicted_df) if source == "netkeiba" else DEFAULT_VENUES
    weekend_meta = {
        "days": [
            {"key": "sat", "label": f"土曜 {sat_str[5:].replace('-', '/')}", "date": sat_str},
            {"key": "sun", "label": f"日曜 {sun_str[5:].replace('-', '/')}", "date": sun_str},
        ],
        "venues": venues_meta,
    }

    # レース前予想スナップショットを保存（後出し防止・結果照合用）
    pred_dir = root_dir / "data" / "predictions"
    pred_dir.mkdir(parents=True, exist_ok=True)
    snapshot_path = pred_dir / f"predictions_{sat_str}.json"
    snapshot_path.write_text(
        json.dumps(
            {
                "weekendStart": sat_str,
                "predictedAt": predicted_at,
                "weekend": weekend_meta,
                "races": races_payload,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    existing_history = _load_existing_history(root_dir / "data" / "keiba_data.json")
    payload = validate_and_export(
        races=races_payload,
        history=existing_history,
        weekend=weekend_meta,
        mode=mode,
        trained_until=model.trained_until or sat_str,
        schema_path=root_dir / "schemas" / "keiba_data.schema.json",
        output_paths=[
            root_dir / "data" / "keiba_data.json",
            root_dir / "web" / "data" / "keiba_data.json",
        ],
    )

    return {
        "snapshot_path": snapshot_path,
        "race_count": len(races_payload),
        "strong_count": sum(1 for r in races_payload.values() if r["confidence"] in ("S", "A")),
        "history_count": len(existing_history),
        "updated_at": payload["updatedAt"],
    }


def _simulate_results_for_snapshot(snapshot: dict[str, Any], seed: int = 202611) -> dict[str, dict[str, Any]]:
    """テスト・デモ用: スナップショット内の各レースに対して確率ベースの確定結果を生成する。"""
    rng = np.random.default_rng(seed)
    results: dict[str, dict[str, Any]] = {}
    for ui_id, race in snapshot["races"].items():
        horses = race["horses"]
        probs = np.array([max(1.0, float(h["winProb"])) for h in horses], dtype=float)
        # 上位5頭以外（その他馬群）の勝率も考慮
        rem = max(5.0, 100.0 - probs.sum())
        all_p = np.append(probs, rem)
        all_p = all_p / all_p.sum()
        winner_idx = int(rng.choice(len(all_p), p=all_p))
        if winner_idx < len(horses):
            w = horses[winner_idx]
            winner_num = int(w["num"])
            win_payout = int(round(float(w["odds"]) * 100))
            runner_up_idx = (winner_idx + 1) % len(horses)
            second_num = int(horses[runner_up_idx]["num"])
            quinella_payout = int(round((float(w["odds"]) + float(horses[runner_up_idx]["odds"])) * 110))
        else:
            winner_num = 16
            second_num = 15
            win_payout = 2800
            quinella_payout = 6400
        results[ui_id] = {
            "winnerNum": winner_num,
            "secondNum": second_num,
            "winPayoutPer100": win_payout,
            "quinellaPayoutPer100": quinella_payout,
        }
    return results


def _evaluate_race_bets(race: dict[str, Any], result: dict[str, Any]) -> tuple[bool, int, str]:
    """レース前買い目（単勝・馬連・三連複・3連単）と確定結果を照合し (hit, payout, summary) を返す。"""
    winner = int(result["winnerNum"])
    second = int(result.get("secondNum", -1))
    third = int(result.get("thirdNum", -1))
    win_pay_100 = int(result.get("winPayoutPer100", 0))
    q_pay_100 = int(result.get("quinellaPayoutPer100", 0))
    trio_pay_100 = int(result.get("trioPayoutPer100", 0))
    trifecta_pay_100 = int(result.get("trifectaPayoutPer100", 0))

    total_payout = 0
    hit_parts: list[str] = []

    for bet in race.get("bets", []):
        b_type = str(bet.get("type", ""))
        combo = str(bet.get("combo", ""))
        amt = int(bet.get("amount", 0))

        if b_type == "単勝":
            nums = [int(x.strip()) for x in combo.split(",") if x.strip().isdigit()]
            if winner in nums and nums:
                unit = amt / len(nums)
                pay = int(round((unit / 100.0) * win_pay_100))
                total_payout += pay
                hit_parts.append(f"単勝{winner}的中({pay:,}円)")
        elif b_type == "馬連" and "-" in combo:
            left_s, right_s = combo.split("-", 1)
            left_nums = [int(x.strip()) for x in left_s.split(",") if x.strip().isdigit()]
            right_nums = [int(x.strip()) for x in right_s.split(",") if x.strip().isdigit()]
            pairs = [(a, b) for a in left_nums for b in right_nums if a != b]
            if pairs:
                unit = amt / len(pairs)
                if any({a, b} == {winner, second} for a, b in pairs):
                    pay = int(round((unit / 100.0) * q_pay_100))
                    total_payout += pay
                    hit_parts.append(f"馬連{min(winner, second)}-{max(winner, second)}的中({pay:,}円)")
        elif ("三連複" in b_type or "3連複" in b_type) and combo.count("-") >= 2 and third > 0:
            p1, p2, p3 = [s.strip() for s in combo.split("-", 2)]
            g1 = [int(x.strip()) for x in p1.split(",") if x.strip().isdigit()]
            g2 = [int(x.strip()) for x in p2.split(",") if x.strip().isdigit()]
            g3 = [int(x.strip()) for x in p3.split(",") if x.strip().isdigit()]
            trios = [{a, b, c} for a in g1 for b in g2 for c in g3 if len({a, b, c}) == 3]
            if trios:
                unit = amt / len(trios)
                if {winner, second, third} in trios:
                    pay = int(round((unit / 100.0) * trio_pay_100))
                    total_payout += pay
                    hit_parts.append(f"三連複的中({pay:,}円)")
        elif ("三連単" in b_type or "3連単" in b_type) and ("→" in combo or ">" in combo) and third > 0:
            sep = "→" if "→" in combo else ">"
            parts = [int(x.strip()) for x in combo.split(sep) if x.strip().isdigit()]
            if len(parts) == 3 and parts == [winner, second, third]:
                pay = int(round((amt / 100.0) * trifecta_pay_100))
                total_payout += pay
                hit_parts.append(f"3連単{winner}→{second}→{third}的中!({pay:,}円)")

    hit = total_payout > 0
    if hit:
        note = f"確定1着:{winner}番 / 2着:{second}番" + (f" / 3着:{third}番。" if third > 0 else "。") + "・".join(hit_parts)
    else:
        note = f"確定1着:{winner}番 / 2着:{second}番" + (f" / 3着:{third}番。" if third > 0 else "。") + "推奨買い目は不的中。"
    return hit, total_payout, note


def run_result_settlement(
    root_dir: Path,
    *,
    snapshot_path: Path | None = None,
    results_path: Path | None = None,
    source: str = "file",
    simulate: bool = False,
    only_strong: bool = True,
    netkeiba_client: NetkeibaClient | None = None,
) -> dict[str, Any]:
    """レース前予想スナップショットと確定結果を照合し、戦績ログと keiba_data.json を更新する。"""
    pred_dir = root_dir / "data" / "predictions"
    if snapshot_path is None:
        snapshots = sorted(pred_dir.glob("predictions_*.json"))
        if not snapshots:
            raise FileNotFoundError(f"予想スナップショットが見つかりません: {pred_dir}")
        snapshot_path = snapshots[-1]

    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    weekend_start = str(snapshot.get("weekendStart", ""))

    res_dir = root_dir / "data" / "results"
    res_dir.mkdir(parents=True, exist_ok=True)
    if results_path is None:
        results_path = res_dir / f"results_{weekend_start}.json"

    if source == "netkeiba":
        client = netkeiba_client or NetkeibaClient(cache_dir=root_dir / "cache" / "netkeiba")
        try:
            results_map = client.fetch_results_for_snapshot(snapshot)
        finally:
            if netkeiba_client is None:
                client.close()
        results_path.write_text(json.dumps(results_map, ensure_ascii=False, indent=2), encoding="utf-8")
    elif results_path.exists():
        results_map = json.loads(results_path.read_text(encoding="utf-8"))
    elif simulate:
        results_map = _simulate_results_for_snapshot(snapshot)
        results_path.write_text(json.dumps(results_map, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        raise FileNotFoundError(
            f"確定結果ファイルが見つかりません: {results_path} （netkeiba取得は --source netkeiba、テスト照合は --simulate を指定してください）"
        )

    settled_at = datetime.now(JST).isoformat(timespec="seconds")
    existing_history = _load_existing_history(root_dir / "data" / "keiba_data.json")
    history_by_id: dict[str, dict[str, Any]] = {str(h["id"]): h for h in existing_history}

    newly_settled = 0
    weekend_stake = 0
    weekend_payout = 0
    weekend_hits = 0

    for ui_id, race in snapshot["races"].items():
        if ui_id not in results_map:
            continue
        if only_strong and race.get("confidence") not in ("S", "A"):
            continue
        res = results_map[ui_id]
        hit, payout, note = _evaluate_race_bets(race, res)
        stake = sum(int(b.get("amount", 0)) for b in race.get("bets", [])) or 1000
        top = race["horses"][0] if race.get("horses") else {"name": "不明", "num": 0}
        bet_summary = " / ".join(f"{b['type']} {b['combo']}" for b in race.get("bets", []))
        grade = str(race.get("grade", "平場"))
        cls = "重賞" if grade in ("G1", "G2", "G3") else ("特別" if grade in ("L", "OP", "特別") else "平場")
        hist_id = f"settle-{race['date']}-{race['venue']}-{race['raceNum']}"

        history_by_id[hist_id] = {
            "id": hist_id,
            "date": str(race["date"]),
            "venue": str(race["venue"]),
            "raceNum": int(race["raceNum"]),
            "name": str(race["name"]),
            "surface": str(race["surface"]),
            "condition": str(race["condition"]),
            "cls": cls,
            "betType": "quinella" if any(b.get("type") == "馬連" for b in race.get("bets", [])) else "win",
            "confidence": str(race["confidence"]),
            "honmei": f"◎{top['name']}",
            "bet": f"{bet_summary} ({stake:,}円)",
            "stake": stake,
            "hit": hit,
            "payout": payout,
            "predictedAt": str(race.get("predictedAt", snapshot.get("predictedAt", settled_at))),
            "settledAt": settled_at,
            "note": note,
        }
        newly_settled += 1
        weekend_stake += stake
        weekend_payout += payout
        if hit:
            weekend_hits += 1

    merged_history = sorted(
        history_by_id.values(),
        key=lambda r: (str(r["date"]), int(r["raceNum"]), str(r["id"])),
        reverse=True,
    )

    current_data_path = root_dir / "data" / "keiba_data.json"
    current_data = json.loads(current_data_path.read_text(encoding="utf-8")) if current_data_path.exists() else {}
    races_out = current_data.get("races", snapshot["races"])

    # 今後の全レースでも確定全着順＆サマリーを自動反映
    for ui_id, race_obj in races_out.items():
        res = results_map.get(ui_id)
        if not res:
            continue
        if isinstance(res.get("fullResults"), list) and res["fullResults"]:
            race_obj["fullResults"] = res["fullResults"]
        if isinstance(res.get("payouts"), list) and res["payouts"]:
            race_obj["payouts"] = res["payouts"]
        w = res.get("winnerNum")
        s = res.get("secondNum")
        t = res.get("thirdNum")
        tan = res.get("winPayoutPer100", 0)
        uma = res.get("quinellaPayoutPer100", 0)
        san = res.get("trioPayoutPer100", 0)
        parts = [f"1着:{w}番"]
        if s and int(s) > 0:
            parts.append(f"2着:{s}番")
        if t and int(t) > 0:
            parts.append(f"3着:{t}番")
        if tan:
            parts.append(f"単勝 {tan:,}円")
        if uma:
            parts.append(f"馬連 {uma:,}円")
        if san:
            parts.append(f"三連複 {san:,}円")
        race_obj["resultSummary"] = " / ".join(parts)

    validate_and_export(
        races=races_out,
        history=merged_history,
        weekend=current_data.get("weekend", snapshot["weekend"]),
        mode=str(current_data.get("mode", "live")),
        trained_until=str(current_data.get("modelInfo", {}).get("trainedUntil", weekend_start)),
        schema_path=root_dir / "schemas" / "keiba_data.schema.json",
        output_paths=[
            root_dir / "data" / "keiba_data.json",
            root_dir / "web" / "data" / "keiba_data.json",
        ],
    )

    roi = round((weekend_payout / weekend_stake) * 100.0, 1) if weekend_stake > 0 else 0.0
    hit_rate = round((weekend_hits / newly_settled) * 100.0, 1) if newly_settled > 0 else 0.0
    return {
        "snapshot_path": snapshot_path,
        "results_path": results_path,
        "settled_races": newly_settled,
        "hits": weekend_hits,
        "hit_rate_pct": hit_rate,
        "stake": weekend_stake,
        "payout": weekend_payout,
        "profit": weekend_payout - weekend_stake,
        "roi_pct": roi,
        "total_history": len(merged_history),
    }
