"""公開HTMLパーサー＆学習・バックテスト用データソース層。

実データ（CSV/キャッシュHTML）が用意されている場合はそれを読み込み、
オフライン開発・ユニットテスト・最小パイプライン検証時には
JRAのレース構造を忠実に再現した決定論的ベンチマークデータセットを生成できる。
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from bs4 import BeautifulSoup

VENUES = ["東京", "京都", "新潟", "中山", "阪神"]
SURFACES = ["芝", "ダート"]
CONDITIONS = ["良", "稍重", "重"]
GRADES = ["G1", "G2", "G3", "L", "特別", "平場"]

HORSE_PREFIXES = [
    "アルカディア", "クロノス", "エメラルド", "ヴァルキリー", "ライトニング",
    "スプリント", "エチゴノ", "ネオ", "アストラル", "サンライズ",
    "ベルベット", "ストーム", "ゴールド", "ミスティック", "クリスタル",
    "シルバー", "オーロラ", "ブレイブ", "ノヴァ", "フェニックス",
]
HORSE_SUFFIXES = [
    "スター", "ブレイブ", "シーカー", "ウインド", "パルス",
    "ノヴァ", "ホシ", "ファンタジア", "キング", "アロー",
    "ムーン", "リバー", "ウェーブ", "ファルコン", "エクスプレス",
]
JOCKEYS = [
    ("C.ルメール", 0.215), ("川田将雅", 0.235), ("戸崎圭太", 0.148),
    ("坂井瑠星", 0.152), ("横山武史", 0.138), ("松山弘平", 0.132),
    ("武豊", 0.125), ("岩田望来", 0.128), ("津村明秀", 0.088),
    ("佐々木大輔", 0.095), ("西村淳也", 0.105), ("団野大成", 0.092),
]
TRAINERS = [
    ("木村哲也", 0.175), ("中内田充正", 0.185), ("矢作芳人", 0.145),
    ("堀宣行", 0.165), ("友道康夫", 0.152), ("杉山晴紀", 0.148),
    ("手塚貴久", 0.118), ("国枝栄", 0.122), ("藤原英昭", 0.138),
]


def parse_race_card_html(html: str, race_id: str) -> list[dict[str, Any]]:
    """公開出馬表HTMLテーブル（tr.HorseList形式）から出走馬情報を抽出する。"""
    soup = BeautifulSoup(html, "lxml")
    rows: list[dict[str, Any]] = []
    for tr in soup.select("tr.HorseList"):
        waku_el = tr.select_one("td[class*='Waku']")
        num_el = tr.select_one("td[class*='Umaban']")
        name_el = tr.select_one(".HorseName a, .HorseName")
        jockey_el = tr.select_one(".Jockey a, .Jockey")
        odds_el = tr.select_one("td.Popular, td.Odds")
        if not (num_el and name_el):
            continue
        try:
            num = int(num_el.get_text(strip=True))
            waku = int(waku_el.get_text(strip=True)) if waku_el else min(8, (num + 1) // 2)
            odds_txt = odds_el.get_text(strip=True).replace(",", "") if odds_el else "10.0"
            odds = float(odds_txt) if odds_txt and odds_txt != "---" else 10.0
        except ValueError:
            continue
        rows.append(
            {
                "race_id": race_id,
                "waku": waku,
                "num": num,
                "horse_name": name_el.get_text(strip=True),
                "jockey": jockey_el.get_text(strip=True) if jockey_el else "不明",
                "odds": max(1.1, odds),
            }
        )
    return rows


def parse_payout_html(html: str) -> dict[str, list[dict[str, Any]]]:
    """確定払戻金HTMLテーブルから単勝・馬連・三連複の払戻情報を抽出する。"""
    soup = BeautifulSoup(html, "lxml")
    payouts: dict[str, list[dict[str, Any]]] = {"win": [], "quinella": [], "trio": []}
    class_map = {"Tansho": "win", "Umaren": "quinella", "Fuku3": "trio"}
    for css_cls, key in class_map.items():
        tr = soup.select_one(f"tr.{css_cls}")
        if not tr:
            continue
        result_td = tr.select_one("td.Result")
        payout_td = tr.select_one("td.Payout")
        if not (result_td and payout_td):
            continue
        combos = [s.strip() for s in result_td.get_text("\n").splitlines() if s.strip()]
        amounts = [
            int(s.replace("円", "").replace(",", "").strip())
            for s in payout_td.get_text("\n").splitlines()
            if s.replace("円", "").replace(",", "").strip().isdigit()
        ]
        for combo, amt in zip(combos, amounts):
            payouts[key].append({"combo": combo, "payout": amt})
    return payouts


def generate_synthetic_history_dataset(
    n_races: int = 160,
    horses_per_race: int = 12,
    start_date: date = date(2026, 4, 4),
    seed: int = 42,
) -> pd.DataFrame:
    """学習・時系列バックテスト用の現実的なJRA過去レースデータセットを生成する。

    特徴量と勝敗の間に現実的な相関（ただし適度なノイズとオッズの市場歪みを含む）を持たせ、
    LightGBMの学習・確率補正・期待値計算・回収率検証を一気通貫でテスト可能にする。
    """
    rng = np.random.default_rng(seed)
    records: list[dict[str, Any]] = []

    current_date = start_date
    for r_idx in range(n_races):
        # 土日開催をシミュレート（6レースごとに日付を1日進める、月〜金はスキップ）
        if r_idx > 0 and r_idx % 6 == 0:
            current_date += timedelta(days=1)
            while current_date.weekday() not in (5, 6):
                current_date += timedelta(days=1)

        venue = VENUES[r_idx % len(VENUES)]
        race_num = (r_idx % 12) + 1
        is_turf = int(rng.random() > 0.42)
        surface = "芝" if is_turf else "ダート"
        distance = int(
            rng.choice([1200, 1400, 1600, 1800, 2000, 2400] if is_turf else [1200, 1400, 1700, 1800])
        )
        condition = str(rng.choice(CONDITIONS, p=[0.70, 0.20, 0.10]))
        if race_num == 11:
            grade = str(rng.choice(["G1", "G2", "G3", "L"], p=[0.20, 0.25, 0.35, 0.20]))
            cls = "重賞" if grade in ("G1", "G2", "G3") else "特別"
            race_name = f"{venue}{grade}特別" if grade == "L" else f"{venue}記念 ({grade})"
        elif race_num >= 9:
            grade = "特別"
            cls = "特別"
            race_name = f"{venue}{race_num}R特別"
        else:
            grade = "平場"
            cls = "平場"
            race_name = f"3歳以上{1 if race_num <= 6 else 2}勝クラス"

        race_id = f"{current_date.strftime('%Y%m%d')}-{venue}-{race_num:02d}"

        # 各馬の潜在能力と観測特徴量を生成
        n_h = horses_per_race
        past_time_idx = rng.normal(55.0, 9.5, size=n_h).clip(30.0, 88.0)
        past_last3f_idx = rng.normal(54.0, 8.5, size=n_h).clip(30.0, 88.0)
        past_avg_rank = (11.0 - (past_time_idx - 35.0) * 0.14 + rng.normal(0, 1.5, size=n_h)).clip(1.2, 14.0)
        course_win_rate = rng.beta(2.0, 9.0, size=n_h)
        course_place_rate = (course_win_rate * 2.3 + rng.beta(1.8, 5.0, size=n_h) * 0.35).clip(0.05, 0.88)
        track_cond_place_rate = rng.beta(2.5, 5.5, size=n_h)
        sire_course_place_rate = rng.beta(3.0, 7.0, size=n_h)
        training_score = rng.normal(76.0, 9.0, size=n_h).clip(52.0, 98.0)
        distance_match = rng.uniform(0.55, 1.0, size=n_h)
        days_since_last = rng.integers(14, 140, size=n_h)
        running_style = rng.integers(1, 5, size=n_h)

        jockey_indices = rng.integers(0, len(JOCKEYS), size=n_h)
        trainer_indices = rng.integers(0, len(TRAINERS), size=n_h)
        jockey_rates = np.array([JOCKEYS[i][1] for i in jockey_indices])
        trainer_rates = np.array([TRAINERS[i][1] for i in trainer_indices])

        # 真の潜在勝率スコア（コース適性・馬場適性・調教がやや市場に織り込まれにくい設定）
        true_strength = (
            0.055 * (past_time_idx - 55.0)
            + 0.045 * (past_last3f_idx - 54.0)
            + 2.4 * (course_place_rate - 0.30)
            + 2.2 * (track_cond_place_rate - 0.30)
            + 1.6 * (sire_course_place_rate - 0.30)
            + 0.042 * (training_score - 76.0)
            + 2.8 * (jockey_rates - 0.13)
            + 1.5 * (trainer_rates - 0.14)
            - 0.08 * (past_avg_rank - 5.5)
        )
        exp_true = np.exp(true_strength - np.max(true_strength))
        true_probs = exp_true / exp_true.sum()

        # 市場オッズ（人気は過去走・騎手に偏り、馬場適性や調教を過小評価する歪みを含む）
        market_strength = (
            0.068 * (past_time_idx - 55.0)
            + 0.030 * (past_last3f_idx - 54.0)
            + 0.9 * (course_place_rate - 0.30)
            + 0.6 * (track_cond_place_rate - 0.30)
            + 4.2 * (jockey_rates - 0.13)
            + rng.normal(0.0, 0.38, size=n_h)
        )
        exp_mkt = np.exp(market_strength - np.max(market_strength))
        mkt_probs = exp_mkt / exp_mkt.sum()
        # JRA控除率20%を反映した単勝オッズ
        odds = np.round((0.80 / np.clip(mkt_probs, 0.012, 0.65)), 1).clip(1.4, 85.0)

        # 真の勝率分布から勝馬・着順をサンプリング
        order = rng.choice(n_h, size=n_h, replace=False, p=true_probs)
        finish_ranks = np.empty(n_h, dtype=int)
        for pos, h_i in enumerate(order):
            finish_ranks[h_i] = pos + 1

        used_names: set[str] = set()
        for i in range(n_h):
            h_name = f"{HORSE_PREFIXES[(r_idx + i) % len(HORSE_PREFIXES)]}{HORSE_SUFFIXES[(r_idx * 3 + i) % len(HORSE_SUFFIXES)]}"
            if h_name in used_names:
                h_name = f"{h_name}{i + 1}"
            used_names.add(h_name)

            num = i + 1
            waku = min(8, (num + 1) // 2)
            j_name, j_rate = JOCKEYS[jockey_indices[i]]
            t_name, t_rate = TRAINERS[trainer_indices[i]]
            is_win = int(finish_ranks[i] == 1)
            win_payout = int(round(odds[i] * 100)) if is_win else 0

            records.append(
                {
                    "race_id": race_id,
                    "date": current_date.isoformat(),
                    "venue": venue,
                    "race_num": race_num,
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
                    "finish_rank": int(finish_ranks[i]),
                    "is_win": is_win,
                    "win_payout_per_100": win_payout,
                }
            )

    return pd.DataFrame(records)


def load_or_build_training_data(csv_path: Path | None = None, *, n_races: int = 160, seed: int = 42) -> pd.DataFrame:
    """実データCSVが存在すれば読み込み、なければ検証用ベンチマークデータを生成する。"""
    if csv_path is not None and Path(csv_path).exists():
        return pd.read_csv(csv_path)
    return generate_synthetic_history_dataset(n_races=n_races, seed=seed)
