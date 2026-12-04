"""netkeiba公開ページ（race.netkeiba.com）専用データ取得＆パーサー。

安全設計:
- CachedRateLimitedFetcher を利用し、既取得ページは `cache/netkeiba/` から再利用
- 新規取得時は最小2.0秒＋ランダムジッターのsleepを必ず挟む
- EUC-JPエンコーディングを安全にデコード（文字化け防止）
- 無料公開ページ（race_list_sub / shutuba_past / result）のみを対象とする
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from bs4 import BeautifulSoup

from keiba_lab.fetcher import CachedRateLimitedFetcher

JRA_VENUE_CODE_MAP: dict[str, str] = {
    "01": "札幌",
    "02": "函館",
    "03": "福島",
    "04": "新潟",
    "05": "東京",
    "06": "中山",
    "07": "中京",
    "08": "京都",
    "09": "阪神",
    "10": "小倉",
}

RACE_LIST_URL = "https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={yyyymmdd}"
SHUTUBA_PAST_URL = "https://race.netkeiba.com/race/shutuba_past.html?race_id={race_id}"
RESULT_URL = "https://race.netkeiba.com/race/result.html?race_id={race_id}"


def decode_netkeiba_venue(race_id: str) -> tuple[str, int]:
    """12桁のnetkeiba race_id（YYYYPPKKDDRR）から (開催場名, レース番号) を返す。"""
    if len(race_id) >= 12 and race_id.isdigit():
        venue = JRA_VENUE_CODE_MAP.get(race_id[4:6], "東京")
        race_num = int(race_id[10:12])
        return venue, race_num
    return "東京", 1


def parse_race_list_html(html: str) -> list[str]:
    """race_list_sub.html から12桁のJRA race_id一覧を重複なく抽出する。"""
    ids = re.findall(r"race_id=(\d{12})", html)
    seen: set[str] = set()
    ordered: list[str] = []
    for rid in ids:
        if rid[4:6] in JRA_VENUE_CODE_MAP and rid not in seen:
            seen.add(rid)
            ordered.append(rid)
    return ordered


def _parse_past_cell(text: str, current_venue: str, current_surface: str, current_distance: int, current_cond: str, race_date: date) -> dict[str, Any] | None:
    """馬柱の過去走セル（td.Past）のテキストから着順・上がり3F・距離・馬場・間隔を抽出する。"""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned or "取消" in cleaned or "除外" in cleaned:
        return None

    # 日付 (YYYY.MM.DD)
    d_match = re.search(r"(\d{4})\.(\d{2})\.(\d{2})", cleaned)
    days_ago: int | None = None
    if d_match:
        try:
            past_d = date(int(d_match.group(1)), int(d_match.group(2)), int(d_match.group(3)))
            days_ago = max(7, (race_date - past_d).days)
        except ValueError:
            days_ago = None

    # 着順: 日付や開催場の直後に出る数字（「京都 5 京都大賞典」形式または「1着」形式）
    rank_match = re.search(r"(?:^|\s)(\d{1,2})着", cleaned)
    if not rank_match:
        rank_match = re.search(r"(?:札幌|函館|福島|新潟|東京|中山|中京|京都|阪神|小倉|大井|川崎|船橋|浦和|園田|門別|盛岡|水沢|金沢|笠松|名古屋|高知|佐賀|[A-Za-z]+)\s+(\d{1,2})\s+", cleaned)
    if not rank_match:
        rank_match = re.search(r"\b([1-9]|1[0-8])\s+\d+頭", cleaned)
    rank = int(rank_match.group(1)) if rank_match else None

    # 芝/ダート + 距離 (例: 芝1600, ダ1400)
    dist_match = re.search(r"(芝|ダ)(\d{3,4})", cleaned)
    p_surface = "芝" if (dist_match and dist_match.group(1) == "芝") else ("ダート" if dist_match else "")
    p_distance = int(dist_match.group(2)) if dist_match else 0

    # 馬場状態 (良/稍/重/不)
    cond_match = re.search(r"(良|稍重|稍|重|不良|不)", cleaned)
    p_cond = ""
    if cond_match:
        c = cond_match.group(1)
        p_cond = "稍重" if c == "稍" else ("不良" if c == "不" else c)

    # 上がり3F (例: (34.2) または 34.2)
    l3f_match = re.search(r"\((\d{2}\.\d)\)", cleaned)
    last3f = float(l3f_match.group(1)) if l3f_match else None

    # 通過順 (例: 3-3-2-2) -> 脚質推定 (1=逃げ, 2=先行, 3=差し, 4=追込)
    pass_match = re.search(r"\b(\d{1,2})-(\d{1,2})", cleaned)
    first_pos = int(pass_match.group(1)) if pass_match else None

    same_venue = current_venue in cleaned
    same_surface = (p_surface == current_surface) if p_surface else False
    dist_diff = abs(p_distance - current_distance) if p_distance > 0 else 400
    same_cond = (p_cond == current_cond) if p_cond else False

    return {
        "rank": rank,
        "days_ago": days_ago,
        "last3f": last3f,
        "first_pos": first_pos,
        "same_venue": same_venue,
        "same_surface": same_surface,
        "dist_diff": dist_diff,
        "same_cond": same_cond,
    }


def _infer_grade_and_class(race_name: str, race_data02: str, race_num: int) -> tuple[str, str]:
    joined = f"{race_name} {race_data02}"
    if "G1" in joined or "Ｇ１" in joined or "GI" in joined and "GII" not in joined and "GIII" not in joined:
        return "G1", "重賞"
    if "G2" in joined or "Ｇ２" in joined or "GII" in joined and "GIII" not in joined:
        return "G2", "重賞"
    if "G3" in joined or "Ｇ３" in joined or "GIII" in joined:
        return "G3", "重賞"
    if "(L)" in joined or "リステッド" in joined:
        return "L", "特別"
    if "オープン" in joined or "OP" in joined:
        return "OP", "特別"
    if race_num >= 9 or "特別" in joined or "賞" in race_name or "ステークス" in race_name or "Ｓ" in race_name:
        return "特別", "特別"
    return "平場", "平場"


def parse_shutuba_past_html(html: str, race_id: str, race_date: date) -> list[dict[str, Any]]:
    """shutuba_past.html を解析し、モデル入力用の1レース分レコード群を返す。"""
    soup = BeautifulSoup(html, "lxml")
    venue, race_num = decode_netkeiba_venue(race_id)

    name_el = soup.select_one(".RaceName")
    data01_el = soup.select_one(".RaceData01")
    data02_el = soup.select_one(".RaceData02")

    race_name = name_el.get_text(" ", strip=True) if name_el else f"{venue}{race_num}R"
    data01 = data01_el.get_text(" ", strip=True) if data01_el else ""
    data02 = data02_el.get_text(" ", strip=True) if data02_el else ""

    # コース・距離・馬場状態
    sd_match = re.search(r"(芝|ダ|障)(\d{3,4})m", data01)
    if sd_match:
        s_char = sd_match.group(1)
        surface = "芝" if s_char == "芝" else ("障害" if s_char == "障" else "ダート")
        distance = int(sd_match.group(2))
    else:
        surface, distance = "芝", 1600

    cond_match = re.search(r"(?:馬場[:：]?\s*|/\s*)(良|稍重|稍|重|不良|不)\b", data01)
    if cond_match:
        c = cond_match.group(1)
        condition = "稍重" if c == "稍" else ("不良" if c == "不" else c)
    else:
        condition = "良"

    time_match = re.search(r"(\d{2}:\d{2})発走", data01)
    start_time = time_match.group(1) if time_match else ""

    grade, cls = _infer_grade_and_class(race_name, data02, race_num)
    is_turf = 1 if surface == "芝" else 0

    rows: list[dict[str, Any]] = []
    for tr in soup.select("tr.HorseList"):
        direct_tds = tr.find_all("td", recursive=False)
        waku_el = tr.select_one("td[class*='Waku1'], td[class*='Waku2'], td[class*='Waku3'], td[class*='Waku4'], td[class*='Waku5'], td[class*='Waku6'], td[class*='Waku7'], td[class*='Waku8']")
        num_el = tr.select_one("td[class*='Umaban']")
        if num_el is None and len(direct_tds) >= 2:
            num_el = direct_tds[1]
        horse_el = tr.select_one(".Horse02 a") or tr.select_one(".HorseName a") or tr.select_one(".HorseName")
        jockey_el = tr.select_one("td.Jockey a") or tr.select_one(".Jockey a") or tr.select_one("td.Jockey")
        trainer_el = tr.select_one("td.Trainer a") or tr.select_one(".Trainer a") or tr.select_one("td.Trainer")
        odds_el = tr.select_one(".Odds_Ninki") or tr.select_one("td.Popular") or tr.select_one("td.Odds")

        if not (num_el and horse_el):
            continue
        num_txt = re.sub(r"\D", "", num_el.get_text(strip=True))
        if not num_txt:
            continue
        num = int(num_txt)
        if num > 18:
            continue
        waku_txt = re.sub(r"\D", "", waku_el.get_text(strip=True)) if waku_el else ""
        waku = int(waku_txt) if (waku_txt and 1 <= int(waku_txt) <= 8) else min(8, (num + 1) // 2)

        trainer_name = trainer_el.get_text(strip=True) if trainer_el else ""
        if not trainer_name:
            info_td = tr.select_one("td.Horse_Info")
            if info_td:
                tm = re.search(r"(?:美浦|栗東|地方|海外)[・･]([^\s]+)", info_td.get_text(" ", strip=True))
                if tm:
                    trainer_name = tm.group(1)
        if not trainer_name:
            trainer_name = "不明"

        odds = 12.0
        if odds_el:
            om = re.search(r"\d+\.\d+", odds_el.get_text(" ", strip=True).replace(",", ""))
            if om:
                odds = max(1.1, float(om.group(0)))

        # 過去5走セルを集計して定量特徴量へ変換
        past_runs: list[dict[str, Any]] = []
        for td in tr.select("td.Past"):
            parsed_run = _parse_past_cell(td.get_text(" ", strip=True), venue, surface, distance, condition, race_date)
            if parsed_run:
                past_runs.append(parsed_run)

        ranks = [r["rank"] for r in past_runs if r["rank"] is not None]
        l3fs = [r["last3f"] for r in past_runs if r["last3f"] is not None]
        days_list = [r["days_ago"] for r in past_runs if r["days_ago"] is not None]
        pos_list = [r["first_pos"] for r in past_runs if r["first_pos"] is not None]

        past_avg_rank = float(np.mean(ranks)) if ranks else 7.5
        # タイム指数近似: 着順の良さ + 上がり3Fの速さ
        avg_l3f = float(np.mean(l3fs)) if l3fs else (35.5 if is_turf else 37.8)
        base_l3f = 34.8 if is_turf else 37.2
        past_last3f_idx = float(np.clip(58.0 + (base_l3f - avg_l3f) * 6.5, 32.0, 88.0))
        past_time_idx = float(np.clip(72.0 - past_avg_rank * 3.1 + (base_l3f - avg_l3f) * 3.0, 32.0, 88.0))

        # コース・馬場・距離適性（過去走から算出、データ不足時は中立事前確率で平滑化）
        same_course_runs = [r for r in past_runs if r["same_venue"] and r["same_surface"]]
        sc_wins = sum(1 for r in same_course_runs if r["rank"] == 1)
        sc_places = sum(1 for r in same_course_runs if r["rank"] is not None and r["rank"] <= 3)
        course_win_rate = (sc_wins + 0.3) / (len(same_course_runs) + 3.0)
        course_place_rate = (sc_places + 0.9) / (len(same_course_runs) + 3.0)

        same_cond_runs = [r for r in past_runs if r["same_cond"]]
        cond_places = sum(1 for r in same_cond_runs if r["rank"] is not None and r["rank"] <= 3)
        track_cond_place_rate = (cond_places + 0.9) / (len(same_cond_runs) + 3.0)

        dist_diffs = [r["dist_diff"] for r in past_runs]
        distance_match = float(np.clip(1.0 - (min(dist_diffs) / 1200.0), 0.45, 1.0)) if dist_diffs else 0.72
        days_since_last = int(min(days_list)) if days_list else 42

        avg_pos = float(np.mean(pos_list)) if pos_list else 6.0
        running_style = 1 if avg_pos <= 2.2 else (2 if avg_pos <= 5.0 else (3 if avg_pos <= 9.0 else 4))

        rows.append(
            {
                "race_id": race_id,
                "netkeiba_race_id": race_id,
                "date": race_date.isoformat(),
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
                "horse_name": horse_el.get_text(strip=True),
                "jockey": jockey_el.get_text(strip=True) if jockey_el else "不明",
                "trainer": trainer_name,
                "start_time": start_time,
                "odds": round(odds, 1),
                "past_avg_rank": round(past_avg_rank, 2),
                "past_time_idx": round(past_time_idx, 1),
                "past_last3f_idx": round(past_last3f_idx, 1),
                "course_win_rate": round(course_win_rate, 4),
                "course_place_rate": round(course_place_rate, 4),
                "track_cond_place_rate": round(track_cond_place_rate, 4),
                "sire_course_place_rate": 0.30,
                "jockey_win_rate": 0.12,
                "trainer_win_rate": 0.12,
                "training_score": round(float(np.clip(74.0 + (55.0 - past_avg_rank * 4.0) * 0.25, 58.0, 92.0)), 1),
                "distance_match_score": round(distance_match, 3),
                "days_since_last_race": days_since_last,
                "running_style_code": running_style,
            }
        )

    return rows


def parse_result_html(html: str) -> dict[str, Any] | None:
    """result.html から確定全着順・1〜3着馬番・単勝/馬連/三連複払戻金・確定単勝オッズを抽出する。"""
    soup = BeautifulSoup(html, "lxml")

    winner_num: int | None = None
    second_num: int | None = None
    third_num: int | None = None
    final_odds: dict[int, float] = {}
    full_results: list[dict[str, Any]] = []

    for tr in soup.select("table.RaceTable01 tr.HorseList, table#All_Result_Table tr.HorseList"):
        tds = tr.find_all("td", recursive=False)
        rank_el = tr.select_one("td.Result_Num div, td.Result_Num")
        umaban_el = tr.select_one("td.Num.Txt_C div, td.Num.Txt_C")
        if not (rank_el and umaban_el):
            continue
        rank_str = rank_el.get_text(strip=True)
        r_txt = re.sub(r"\D", "", rank_str)
        u_txt = re.sub(r"\D", "", umaban_el.get_text(strip=True))
        if not u_txt:
            continue
        u_val = int(u_txt)
        r_val = int(r_txt) if r_txt else None
        if r_val == 1 and winner_num is None:
            winner_num = u_val
        elif r_val == 2 and second_num is None:
            second_num = u_val
        elif r_val == 3 and third_num is None:
            third_num = u_val

        # 全着順テーブルの各列を抽出（HTMLの列数不足時は安全にフォールバック）
        def _td_text(idx: int) -> str:
            return tds[idx].get_text(" ", strip=True) if idx < len(tds) else ""

        waku_txt = re.sub(r"\D", "", _td_text(1))
        waku_val = int(waku_txt) if (waku_txt and 1 <= int(waku_txt) <= 8) else min(8, (u_val + 1) // 2)
        horse_name = _td_text(3)
        sex_age = _td_text(4)
        jockey_weight = _td_text(5)
        jockey_name = _td_text(6)
        finish_time = _td_text(7)
        margin = _td_text(8)
        pop_txt = re.sub(r"\D", "", _td_text(9))
        popularity = int(pop_txt) if pop_txt else None

        odds_val: float | None = None
        odds_td = tds[10] if len(tds) > 10 else tr.select_one("td.Odds.Txt_R, td.Odds span, td.Odds")
        if odds_td:
            om = re.search(r"\d+\.\d+", odds_td.get_text(strip=True).replace(",", ""))
            if om:
                odds_val = max(1.1, float(om.group(0)))
                final_odds[u_val] = odds_val

        last3f = _td_text(11)
        trainer = _td_text(13)
        horse_weight = _td_text(14)

        full_results.append(
            {
                "rank": r_val if r_val is not None else rank_str,
                "waku": waku_val,
                "num": u_val,
                "name": horse_name,
                "sexAge": sex_age,
                "weight": jockey_weight,
                "jockey": jockey_name,
                "time": finish_time,
                "margin": margin,
                "popularity": popularity,
                "odds": odds_val,
                "last3f": last3f,
                "trainer": trainer,
                "horseWeight": horse_weight,
            }
        )

    def _parse_payout_row(css_cls: str, label: str, group_size: int, sep: str) -> dict[str, Any] | None:
        tr = soup.select_one(f"tr.{css_cls}")
        if not tr:
            return None
        res_el = tr.select_one("td.Result")
        pay_el = tr.select_one("td.Payout")
        ninki_el = tr.select_one("td.Ninki")
        if not (res_el and pay_el):
            return None
        nums = re.findall(r"\d+", res_el.get_text(" ", strip=True))
        amounts = [int(a.replace(",", "")) for a in re.findall(r"([\d,]+)円", pay_el.get_text(" ", strip=True))]
        ninkis = re.findall(r"\d+人気", ninki_el.get_text(" ", strip=True)) if ninki_el else []
        entries: list[dict[str, Any]] = []
        for idx, amt in enumerate(amounts):
            chunk = nums[idx * group_size : (idx + 1) * group_size]
            combo = sep.join(chunk) if chunk else "-"
            entries.append(
                {
                    "combo": combo,
                    "payout": amt,
                    "popularity": ninkis[idx] if idx < len(ninkis) else "",
                }
            )
        return {"type": label, "entries": entries} if entries else None

    payout_defs = [
        ("Tansho", "単勝", 1, "-"),
        ("Fukusho", "複勝", 1, "-"),
        ("Wakuren", "枠連", 2, " - "),
        ("Umaren", "馬連", 2, " - "),
        ("Wide", "ワイド", 2, " - "),
        ("Umatan", "馬単", 2, " → "),
        ("Fuku3", "3連複", 3, " - "),
        ("Tan3", "3連単", 3, " → "),
    ]
    payouts_list: list[dict[str, Any]] = []
    for css_cls, label, gsize, sep in payout_defs:
        parsed_row = _parse_payout_row(css_cls, label, gsize, sep)
        if parsed_row:
            payouts_list.append(parsed_row)

    def _first_payout_by_label(label: str) -> int:
        for p in payouts_list:
            if p["type"] == label and p["entries"]:
                return int(p["entries"][0]["payout"])
        return 0

    win_payout = _first_payout_by_label("単勝")
    quinella_payout = _first_payout_by_label("馬連")
    trio_payout = _first_payout_by_label("3連複")
    trifecta_payout = _first_payout_by_label("3連単")

    if winner_num is None:
        tr_tan = soup.select_one("tr.Tansho td.Result")
        if tr_tan:
            m = re.search(r"\d+", tr_tan.get_text(strip=True))
            if m:
                winner_num = int(m.group(0))
    if winner_num is None:
        return None

    return {
        "winnerNum": winner_num,
        "secondNum": second_num if second_num is not None else -1,
        "thirdNum": third_num if third_num is not None else -1,
        "winPayoutPer100": win_payout,
        "quinellaPayoutPer100": quinella_payout,
        "trioPayoutPer100": trio_payout,
        "trifectaPayoutPer100": trifecta_payout,
        "payouts": payouts_list,
        "finalOdds": final_odds,
        "fullResults": full_results,
    }


class NetkeibaClient:
    """キャッシュ＋2秒間隔制御付き netkeiba 公開ページクライアント。"""

    def __init__(
        self,
        cache_dir: Path | str = Path("cache/netkeiba"),
        min_interval_sec: float = 2.0,
        jitter_sec: float = 0.5,
        fetcher: CachedRateLimitedFetcher | None = None,
    ) -> None:
        self._owns_fetcher = fetcher is None
        self.fetcher = fetcher or CachedRateLimitedFetcher(
            cache_dir=cache_dir,
            min_interval_sec=min_interval_sec,
            jitter_sec=jitter_sec,
        )

    def close(self) -> None:
        if self._owns_fetcher:
            self.fetcher.close()

    def __enter__(self) -> NetkeibaClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def fetch_race_ids(self, target_date: date, *, force_refresh: bool = False) -> list[str]:
        url = RACE_LIST_URL.format(yyyymmdd=target_date.strftime("%Y%m%d"))
        res = self.fetcher.fetch(url, force_refresh=force_refresh, encoding="utf-8")
        return parse_race_list_html(res.content)

    def fetch_weekend_cards(self, sat_date: date, sun_date: date, *, max_races: int | None = None) -> pd.DataFrame:
        """土日の全レース出馬表＋過去5走を取得して1つのDataFrameにまとめる。"""
        all_rows: list[dict[str, Any]] = []
        fetched_races = 0
        for d in (sat_date, sun_date):
            race_ids = self.fetch_race_ids(d)
            for rid in race_ids:
                if max_races is not None and fetched_races >= max_races:
                    break
                url = SHUTUBA_PAST_URL.format(race_id=rid)
                res = self.fetcher.fetch(url, encoding="auto")
                rows = parse_shutuba_past_html(res.content, rid, d)
                all_rows.extend(rows)
                fetched_races += 1
        return pd.DataFrame(all_rows)

    def fetch_results_for_snapshot(self, snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """スナップショット内の各レース（netkeibaRaceId付き）の確定結果・払戻金を取得する。"""
        results: dict[str, dict[str, Any]] = {}
        for ui_id, race in snapshot.get("races", {}).items():
            rid = str(race.get("netkeibaRaceId", ""))
            if not (len(rid) == 12 and rid.isdigit()):
                continue
            url = RESULT_URL.format(race_id=rid)
            res = self.fetcher.fetch(url, encoding="auto")
            parsed = parse_result_html(res.content)
            if parsed:
                results[ui_id] = parsed
        return results
