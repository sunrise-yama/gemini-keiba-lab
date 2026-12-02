"""NetkeibaClient（EUC-JPデコード・過去5走パース・結果照合）のユニット＆結合テスト。"""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import httpx
import jsonschema

from keiba_lab.fetcher import CachedRateLimitedFetcher
from keiba_lab.netkeiba_client import (
    NetkeibaClient,
    parse_race_list_html,
    parse_result_html,
    parse_shutuba_past_html,
)
from keiba_lab.workflow import run_result_settlement, run_weekend_prediction

ROOT_DIR = Path(__file__).resolve().parent.parent

SAMPLE_RACE_LIST_HTML = """
<div class="RaceList_Box">
  <a href="../race/shutuba.html?race_id=202605050811">11R ジャパンカップ</a>
  <a href="../race/shutuba.html?race_id=202608060811">11R 京阪杯</a>
  <a href="../race/shutuba.html?race_id=202605050811">重複リンク</a>
</div>
"""

SAMPLE_SHUTUBA_PAST_HTML = """
<html><head><meta charset="euc-jp"></head><body>
  <h1 class="RaceName">ジャパンカップ (G1)</h1>
  <div class="RaceData01">15:40発走 / 芝2400m (左) / 天候:晴 / 馬場:良</div>
  <div class="RaceData02"><span>5回</span><span>東京</span><span>8日目</span><span>サラ系3歳以上</span><span>オープン</span></div>
  <table>
    <tr class="HorseList">
      <td class="Waku3">3</td>
      <td class="Umaban">5</td>
      <td class="Horse02"><a href="#">アルカディアスター</a></td>
      <td class="Jockey"><a href="#">C.ルメール</a></td>
      <td class="Trainer"><a href="#">木村哲也</a></td>
      <td class="Odds_Ninki">4.2 (1人気)</td>
      <td class="Past">2026.11.01 東京 1着 18頭 芝2000 良 1:58.1 3-3-2 (33.4)</td>
      <td class="Past">2026.06.28 東京 2着 16頭 芝2400 良 2:24.2 4-4-3 (33.8)</td>
    </tr>
    <tr class="HorseList">
      <td class="Waku5">5</td>
      <td class="Umaban">9</td>
      <td class="Horse02"><a href="#">クロノスブレイブ</a></td>
      <td class="Jockey"><a href="#">川田将雅</a></td>
      <td class="Trainer"><a href="#">中内田充正</a></td>
      <td class="Odds_Ninki">5.4 (2人気)</td>
      <td class="Past">2026.10.18 京都 4着 15頭 芝2200 稍 2:13.0 6-6-5 (34.9)</td>
      <td class="Past">2026.05.31 東京 3着 18頭 芝2400 良 2:24.8 7-7-6 (34.2)</td>
    </tr>
  </table>
</body></html>
"""

SAMPLE_RESULT_HTML = """
<html><head><meta charset="euc-jp"></head><body>
  <table class="RaceTable01">
    <tr class="HorseList"><td class="Result_Num"><div>1</div></td><td class="Num Txt_C"><div>5</div></td></tr>
    <tr class="HorseList"><td class="Result_Num"><div>2</div></td><td class="Num Txt_C"><div>9</div></td></tr>
  </table>
  <table class="Payout_Detail_Table">
    <tr class="Tansho"><td class="Result">5</td><td class="Payout">420円</td></tr>
    <tr class="Umaren"><td class="Result">5 - 9</td><td class="Payout">1,280円</td></tr>
  </table>
</body></html>
"""


def test_netkeiba_parsers_extract_ids_past_runs_and_results() -> None:
    ids = parse_race_list_html(SAMPLE_RACE_LIST_HTML)
    assert ids == ["202605050811", "202608060811"]

    rows = parse_shutuba_past_html(SAMPLE_SHUTUBA_PAST_HTML, "202605050811", date(2026, 11, 29))
    assert len(rows) == 2
    h1 = rows[0]
    assert h1["venue"] == "東京"
    assert h1["race_num"] == 11
    assert h1["grade"] == "G1"
    assert h1["surface"] == "芝"
    assert h1["distance"] == 2400
    assert h1["condition"] == "良"
    assert h1["horse_name"] == "アルカディアスター"
    assert h1["past_avg_rank"] == 1.5
    assert h1["days_since_last_race"] == 28

    res = parse_result_html(SAMPLE_RESULT_HTML)
    assert res is not None
    assert res["winnerNum"] == 5
    assert res["secondNum"] == 9
    assert res["winPayoutPer100"] == 420
    assert res["quinellaPayoutPer100"] == 1280
    assert len(res["fullResults"]) == 2
    assert res["fullResults"][0]["rank"] == 1
    assert res["fullResults"][0]["num"] == 5


def test_end_to_end_netkeiba_source_predict_and_settle_with_eucjp(tmp_path: Path) -> None:
    (tmp_path / "schemas").mkdir(parents=True)
    (tmp_path / "data").mkdir(parents=True)
    (tmp_path / "web" / "data").mkdir(parents=True)
    shutil.copy(ROOT_DIR / "schemas" / "keiba_data.schema.json", tmp_path / "schemas" / "keiba_data.schema.json")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "race_list_sub.html" in url:
            if "20261129" in url:
                return httpx.Response(200, content=SAMPLE_RACE_LIST_HTML.encode("utf-8"))
            return httpx.Response(200, content=b"<div></div>")
        if "shutuba_past.html" in url:
            return httpx.Response(200, content=SAMPLE_SHUTUBA_PAST_HTML.encode("euc-jp"))
        if "result.html" in url:
            return httpx.Response(200, content=SAMPLE_RESULT_HTML.encode("euc-jp"))
        return httpx.Response(404)

    fetcher = CachedRateLimitedFetcher(
        cache_dir=tmp_path / "cache" / "netkeiba",
        min_interval_sec=0.0,
        jitter_sec=0.0,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    nk_client = NetkeibaClient(fetcher=fetcher)

    pred_summary = run_weekend_prediction(
        tmp_path,
        sat_date=date(2026, 11, 28),
        source="netkeiba",
        max_races=1,
        mode="live",
        netkeiba_client=nk_client,
    )
    assert pred_summary["race_count"] == 1

    settle_summary = run_result_settlement(
        tmp_path,
        source="netkeiba",
        only_strong=False,
        netkeiba_client=nk_client,
    )
    assert settle_summary["settled_races"] == 1
    assert settle_summary["hits"] == 1
    assert settle_summary["payout"] > 0

    exported = json.loads((tmp_path / "web" / "data" / "keiba_data.json").read_text(encoding="utf-8"))
    schema = json.loads((tmp_path / "schemas" / "keiba_data.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(instance=exported, schema=schema)
