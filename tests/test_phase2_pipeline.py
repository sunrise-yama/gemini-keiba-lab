"""Phase 2 パイプラインのユニット＆結合テスト。"""

from __future__ import annotations

from pathlib import Path

import httpx
import numpy as np

from keiba_lab.backtest import run_backtest
from keiba_lab.data_source import (
    generate_synthetic_history_dataset,
    parse_payout_html,
    parse_race_card_html,
)
from keiba_lab.exporter import build_races_payload, validate_and_export
from keiba_lab.fetcher import CachedRateLimitedFetcher
from keiba_lab.model import KeibaWinModel

ROOT_DIR = Path(__file__).resolve().parent.parent


def test_cached_rate_limited_fetcher_skips_network_on_hit_and_sleeps_between_misses(tmp_path: Path) -> None:
    calls: list[str] = []
    sleeps: list[float] = []
    fake_now = [100.0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text=f"<html><body>{request.url}</body></html>")

    def fake_sleep(sec: float) -> None:
        sleeps.append(sec)
        fake_now[0] += sec

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fetcher = CachedRateLimitedFetcher(
        cache_dir=tmp_path / "cache",
        min_interval_sec=1.5,
        jitter_sec=0.0,
        client=client,
        sleep_fn=fake_sleep,
        clock_fn=lambda: fake_now[0],
    )

    r1 = fetcher.fetch("https://example.local/race/1")
    assert not r1.from_cache
    assert fetcher.network_request_count == 1
    assert len(sleeps) == 0

    # 同一URL再取得はキャッシュヒットし、通信もsleepも発生しない
    r2 = fetcher.fetch("https://example.local/race/1")
    assert r2.from_cache
    assert r2.content == r1.content
    assert fetcher.network_request_count == 1
    assert fetcher.cache_hit_count == 1
    assert len(sleeps) == 0

    # 別URL取得時はレート制限のsleepが発生する
    r3 = fetcher.fetch("https://example.local/race/2")
    assert not r3.from_cache
    assert fetcher.network_request_count == 2
    assert len(sleeps) == 1
    assert sleeps[0] >= 1.5


def test_html_parsers_extract_race_card_and_payouts() -> None:
    card_html = """
    <table>
      <tr class="HorseList">
        <td class="Waku3">3</td>
        <td class="Umaban">5</td>
        <td class="HorseName"><a href="#">アルカディアスター</a></td>
        <td class="Jockey"><a href="#">C.ルメール</a></td>
        <td class="Popular">4.2</td>
      </tr>
    </table>
    """
    horses = parse_race_card_html(card_html, "20261129-東京-11")
    assert len(horses) == 1
    assert horses[0]["waku"] == 3
    assert horses[0]["num"] == 5
    assert horses[0]["horse_name"] == "アルカディアスター"
    assert horses[0]["odds"] == 4.2

    payout_html = """
    <table>
      <tr class="Tansho"><td class="Result">5</td><td class="Payout">420円</td></tr>
      <tr class="Umaren"><td class="Result">5 - 9</td><td class="Payout">1,280円</td></tr>
    </table>
    """
    payouts = parse_payout_html(payout_html)
    assert payouts["win"] == [{"combo": "5", "payout": 420}]
    assert payouts["quinella"] == [{"combo": "5 - 9", "payout": 1280}]


def test_lightgbm_pipeline_backtest_and_schema_export(tmp_path: Path) -> None:
    df = generate_synthetic_history_dataset(n_races=90, seed=123)
    race_ids = df[["date", "race_id"]].drop_duplicates().sort_values(["date", "race_id"])["race_id"].tolist()
    train_df = df[df["race_id"].isin(set(race_ids[:65]))]
    test_df = df[df["race_id"].isin(set(race_ids[65:]))]

    model = KeibaWinModel(random_state=123)
    metrics = model.fit(train_df, calib_ratio=0.2)
    assert metrics.val_auc > 0.50

    # モデル保存・再読込の検証
    model_path = model.save(tmp_path / "model.pkl")
    loaded = KeibaWinModel.load(model_path)

    pred_df = loaded.predict(test_df)
    # 各レースの補正後勝率合計が 1.0 になること
    sums = pred_df.groupby("race_id")["pred_win_prob"].sum()
    assert np.allclose(sums.to_numpy(), 1.0, atol=1e-4)

    report = run_backtest(pred_df, stake_per_race=1000, min_ev=0.0)
    assert report.bet_races == 25
    assert len(report.history_records) == 25

    # スキーマ検証付きJSONエクスポートの検証
    latest_dates = sorted(pred_df["date"].unique())[-2:]
    day_map = {latest_dates[0]: "sat", latest_dates[-1]: "sun"}
    weekend_df = pred_df[pred_df["date"].isin(latest_dates)]
    races_payload = build_races_payload(weekend_df, day_key_by_date=day_map)

    weekend_meta = {
        "days": [
            {"key": "sat", "label": f"土曜 {latest_dates[0][5:]}", "date": latest_dates[0]},
            {"key": "sun", "label": f"日曜 {latest_dates[-1][5:]}", "date": latest_dates[-1]},
        ],
        "venues": [
            {"name": v, "turfCondition": "良", "dirtCondition": "良", "cushion": "9.2（標準）"}
            for v in sorted(weekend_df["venue"].unique())
        ],
    }

    out_json = tmp_path / "keiba_data.json"
    exported = validate_and_export(
        races=races_payload,
        history=report.history_records,
        weekend=weekend_meta,
        mode="sample",
        trained_until=metrics.trained_until,
        schema_path=ROOT_DIR / "schemas" / "keiba_data.schema.json",
        output_paths=[out_json],
    )
    assert out_json.exists()
    assert exported["schemaVersion"] == "1.0.0"
    assert len(exported["races"]) > 0
