"""2026/11/28・11/29 JRA全48レース実データ反映＆ジャパンカップGemini予想・オレ実購入登録スクリプト。"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import jsonschema

from keiba_lab.fetcher import CachedRateLimitedFetcher
from keiba_lab.netkeiba_client import NetkeibaClient
from keiba_lab.workflow import run_result_settlement, run_weekend_prediction

ROOT = Path(__file__).resolve().parent.parent

GEMINI_JC_BETS: list[dict[str, Any]] = [
    {"type": "三連複", "combo": "4 - 9 - 16", "amount": 500, "expectedReturn": "3AI最大公約数のド本線"},
    {"type": "三連複", "combo": "8 - 9 - 16", "amount": 300, "expectedReturn": "的中! 3,060円（1,020円×3）"},
    {"type": "三連複", "combo": "6 - 9 - 16", "amount": 200, "expectedReturn": "昨年JC1〜3着再現"},
    {"type": "三連複", "combo": "9 - 10 - 16", "amount": 200, "expectedReturn": "牝56kg×R.ムーア妙味"},
    {"type": "三連複", "combo": "4 - 8 - 9", "amount": 200, "expectedReturn": "押さえ（9-4軸）"},
    {"type": "三連複", "combo": "4 - 6 - 9", "amount": 100, "expectedReturn": "押さえ（9-4軸）"},
    {"type": "三連複", "combo": "4 - 9 - 10", "amount": 100, "expectedReturn": "押さえ（9-4軸）"},
    {"type": "三連複", "combo": "3 - 9 - 16", "amount": 100, "expectedReturn": "穴: メイショウタバル"},
    {"type": "三連複", "combo": "5 - 9 - 16", "amount": 100, "expectedReturn": "穴: シェイクユアハート"},
    {"type": "三連複", "combo": "9 - 14 - 16", "amount": 100, "expectedReturn": "穴: タガノデュード"},
    {"type": "三連複", "combo": "2 - 9 - 16", "amount": 100, "expectedReturn": "穴: コスモキュランダ"},
]

DEFAULT_USER_BETS: list[dict[str, Any]] = [
    {
        "id": "ub-jc-20261129-hit",
        "raceKey": "2026-11-29-東京-12",
        "date": "2026-11-29",
        "venue": "東京",
        "raceNum": 12,
        "raceName": "ジャパンC",
        "type": "三連複",
        "combo": "8 - 9 - 16",
        "amount": 300,
        "payout": 3060,
        "hit": True,
        "note": "本線的中！（三連複 1,020円 × 300円）",
    },
    {
        "id": "ub-jc-20261129-other",
        "raceKey": "2026-11-29-東京-12",
        "date": "2026-11-29",
        "venue": "東京",
        "raceNum": 12,
        "raceName": "ジャパンC",
        "type": "その他",
        "combo": "その他買い目（詳細メモなし）",
        "amount": 2700,
        "payout": 0,
        "hit": False,
        "note": "合計3,000円購入のうち残り2,700円分",
    },
]


def main() -> None:
    # 試作サンプル履歴をすべてクリアし、実データのみを保持する
    master_path = ROOT / "data" / "keiba_data.json"
    if master_path.exists():
        cur = json.loads(master_path.read_text(encoding="utf-8"))
        cur["history"] = []
        master_path.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")

    fetcher = CachedRateLimitedFetcher(
        cache_dir=ROOT / "cache" / "netkeiba",
        min_interval_sec=1.0,
        jitter_sec=0.2,
    )
    client = NetkeibaClient(fetcher=fetcher)
    try:
        p_sum = run_weekend_prediction(
            ROOT,
            sat_date=date(2026, 11, 28),
            source="netkeiba",
            mode="live",
            netkeiba_client=client,
        )
        print("PREDICT_DONE:", p_sum)

        s_sum = run_result_settlement(
            ROOT,
            source="netkeiba",
            only_strong=False,
            netkeiba_client=client,
        )
        print("SETTLE_DONE:", s_sum)
    finally:
        client.close()

    # 結果マップと keiba_data.json を読み込み、全48レースへ確定全着順・オッズを反映
    # 戦績ログ（history）は試作データをすべて除外し、実予想したジャパンC (G1) のみ残す
    data = json.loads(master_path.read_text(encoding="utf-8"))
    results_path = ROOT / "data" / "results" / "results_2026-11-28.json"
    results_map: dict[str, Any] = json.loads(results_path.read_text(encoding="utf-8")) if results_path.exists() else {}

    for ui_id, race in data["races"].items():
        race.pop("aiHit", None)
        res = results_map.get(ui_id)
        if res:
            if isinstance(res.get("fullResults"), list) and res["fullResults"]:
                race["fullResults"] = res["fullResults"]
            if isinstance(res.get("payouts"), list) and res["payouts"]:
                race["payouts"] = res["payouts"]
            w = res.get("winnerNum")
            s = res.get("secondNum")
            t = res.get("thirdNum")
            tan = res.get("winPayoutPer100", 0)
            uma = res.get("quinellaPayoutPer100", 0)
            san = res.get("trioPayoutPer100", 0)
            parts = [f"1着:{w}番", f"2着:{s}番"]
            if t and int(t) > 0:
                parts.append(f"3着:{t}番")
            if tan:
                parts.append(f"単勝 {tan:,}円")
            if uma:
                parts.append(f"馬連 {uma:,}円")
            if san:
                parts.append(f"三連複 {san:,}円")
            race["resultSummary"] = " / ".join(parts)

            # 確定オッズがあれば出馬表のオッズとEVも実数値で補完
            f_odds = res.get("finalOdds", {})
            if isinstance(f_odds, dict) and f_odds:
                for h in race.get("horses", []):
                    od = f_odds.get(str(h["num"])) or f_odds.get(h["num"])
                    if od:
                        h["odds"] = float(od)
                        h["ev"] = round((float(h["winProb"]) / 100.0) * float(od), 2)

    # ジャパンカップ（sun-東京-12）へスクショのGemini実予想（3AI共通軸 9-16-4 / 三連複11点 2,000円）を反映
    jc_id = "sun-東京-12"
    if jc_id in data["races"]:
        jc = data["races"][jc_id]
        jc["grade"] = "G1"
        jc["confidence"] = "S"
        jc["analysisMode"] = "3AI共通軸（Gemini勝負買い目・11点2,000円）"
        jc["bets"] = GEMINI_JC_BETS
        jc["aiHit"] = True

        # 全着順データから実馬名・枠・騎手・調教師・確定オッズを引き、スクショ通りのGemini印（◎9 ○16 ▲4 △8 ☆6）へ揃える
        fr_by_num = {int(x["num"]): x for x in jc.get("fullResults", [])}
        jc_pick_specs = [
            ("◎", 9, 25.0, {"past": 95, "course": 92, "track": 91, "training": 93}),
            ("○", 16, 22.0, {"past": 91, "course": 94, "track": 90, "training": 90}),
            ("▲", 4, 17.5, {"past": 89, "course": 91, "track": 88, "training": 89}),
            ("△", 8, 21.0, {"past": 92, "course": 88, "track": 90, "training": 92}),
            ("☆", 6, 8.5, {"past": 84, "course": 87, "track": 85, "training": 84}),
        ]
        if all(num in fr_by_num for _, num, _, _ in jc_pick_specs):
            jc_horses = []
            for mark, num, win_prob, scores in jc_pick_specs:
                fr = fr_by_num[num]
                od = float(fr["odds"]) if fr.get("odds") else 5.0
                jc_horses.append(
                    {
                        "waku": int(fr["waku"]),
                        "num": num,
                        "name": str(fr["name"]),
                        "jockey": str(fr["jockey"]),
                        "trainer": str(fr["trainer"]),
                        "mark": mark,
                        "winProb": win_prob,
                        "odds": od,
                        "ev": round((win_prob / 100.0) * od, 2),
                        "scores": scores,
                    }
                )
            jc["horses"] = jc_horses
            jc["rationale"]["past"] = "3AI共通軸の◎⑨カランダガン・○⑯ダノンデサイル・▲④クロワデュノールに能力上位△⑧オンブズマンを加えた王道評価。"

        jc["rationale"]["news"] = (
            "【Gemini勝負予想】発走(15:40)直前、3AIの共通軸 ⑨カランダガン・⑯ダノンデサイル・④クロワデュノールを軸に"
            "三連複11点・計2,000円を構成。本線 ⑧-⑨-⑯（300円）が見事的中し、払戻 3,060円（+1,060円 / 回収率153.0%）！"
        )

        # 戦績ログは実予想のジャパンC (G1) のみを初期実戦レコードとして残す
        jc_hist_id = "settle-2026-11-29-東京-12"
        updated_jc_hist = {
            "id": jc_hist_id,
            "date": "2026-11-29",
            "venue": "東京",
            "raceNum": 12,
            "name": "ジャパンC (G1)",
            "surface": "芝",
            "condition": "良",
            "cls": "重賞",
            "betType": "trio",
            "confidence": "S",
            "honmei": "◎⑨カランダガン / ⑯ダノンデサイル",
            "bet": "三連複11点 8-9-16他 (2,000円)",
            "stake": 2000,
            "hit": True,
            "payout": 3060,
            "predictedAt": "2026-11-29T15:35:00+09:00",
            "settledAt": "2026-11-29T15:50:00+09:00",
            "note": "1着⑧オンブズマン / 2着⑨カランダガン / 3着⑯ダノンデサイル。本線 ⑧-⑨-⑯（300円）が三連複1,020円的中！払戻3,060円（+1,060円）。",
        }
        data["history"] = [updated_jc_hist]

    # オレの実購入記録（初期値）を付与
    data["defaultUserBets"] = DEFAULT_USER_BETS

    schema = json.loads((ROOT / "schemas" / "keiba_data.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(instance=data, schema=schema)

    serialized = json.dumps(data, ensure_ascii=False, indent=2)
    master_path.write_text(serialized, encoding="utf-8")
    (ROOT / "web" / "data" / "keiba_data.json").write_text(serialized, encoding="utf-8")
    print(f"SUCCESS: Exported {len(data['races'])} real races and {len(data['history'])} history records.")


if __name__ == "__main__":
    main()
