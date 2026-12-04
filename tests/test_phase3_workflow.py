"""Phase 3 週末2コマンド運用ワークフロー（keiba-predict / keiba-settle）の結合テスト。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import jsonschema

from keiba_lab.cli import predict_main, settle_main

ROOT_DIR = Path(__file__).resolve().parent.parent


def test_predict_and_settle_cli_end_to_end_idempotent(tmp_path: Path) -> None:
    # テスト用の一時プロジェクトルートを作成（スキーマと定性メモのみ配置）
    (tmp_path / "schemas").mkdir(parents=True)
    (tmp_path / "data").mkdir(parents=True)
    (tmp_path / "web" / "data").mkdir(parents=True)
    shutil.copy(ROOT_DIR / "schemas" / "keiba_data.schema.json", tmp_path / "schemas" / "keiba_data.schema.json")
    (tmp_path / "data" / "qualitative_notes.json").write_text(
        json.dumps({"sun-東京-11": "【テスト定性メモ】最終追い切り抜群"}, ensure_ascii=False),
        encoding="utf-8",
    )

    # 1. 予想JSON生成コマンド実行
    predict_main(["--root", str(tmp_path), "--sat-date", "2026-12-05", "--mode", "live"])

    snapshot_file = tmp_path / "data" / "predictions" / "predictions_2026-12-05.json"
    web_json = tmp_path / "web" / "data" / "keiba_data.json"
    assert snapshot_file.exists()
    assert web_json.exists()

    data_after_predict = json.loads(web_json.read_text(encoding="utf-8"))
    assert data_after_predict["mode"] == "live"
    assert len(data_after_predict["races"]) == 72
    assert "最終追い切り抜群" in data_after_predict["races"]["sun-東京-11"]["rationale"]["news"]

    # 2. 確定結果照合コマンド実行（シミュレーションモード）
    settle_main(["--root", str(tmp_path), "--simulate"])
    data_after_settle = json.loads(web_json.read_text(encoding="utf-8"))
    first_count = len(data_after_settle["history"])
    assert first_count > 0

    # 同じスナップショットで再実行しても重複レコードが増えないこと（冪等性）
    settle_main(["--root", str(tmp_path)])
    data_after_resettle = json.loads(web_json.read_text(encoding="utf-8"))
    assert len(data_after_resettle["history"]) == first_count

    # スキーマ準拠の最終確認
    schema = json.loads((tmp_path / "schemas" / "keiba_data.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(instance=data_after_resettle, schema=schema)


def test_virtual_bets_include_trio_and_bold_trifecta_and_settle_correctly() -> None:
    from keiba_lab.model import build_virtual_bets
    from keiba_lab.workflow import _evaluate_race_bets

    horses = [
        {"num": 8, "odds": 4.0},
        {"num": 9, "odds": 4.6},
        {"num": 16, "odds": 4.6},
        {"num": 4, "odds": 6.1},
    ]
    bets = build_virtual_bets(horses, stake=1000)
    types = [b["type"] for b in bets]
    assert types == ["単勝", "馬連", "三連複", "3連単（強気1点）"]
    assert sum(b["amount"] for b in bets) == 1000
    assert bets[3]["combo"] == "8 → 9 → 16"
    assert bets[3]["amount"] == 100

    # 8 -> 9 -> 16 で完全的中した場合の払戻照合（単勝・馬連・三連複・3連単すべて的中）
    hit, payout, note = _evaluate_race_bets(
        {"bets": bets},
        {
            "winnerNum": 8,
            "secondNum": 9,
            "thirdNum": 16,
            "winPayoutPer100": 400,
            "quinellaPayoutPer100": 830,
            "trioPayoutPer100": 1020,
            "trifectaPayoutPer100": 3710,
        },
    )
    assert hit is True
    # 300*4.0 + 100*8.3 + 200*10.2 + 100*37.1 = 1200 + 830 + 2040 + 3710 = 7780
    assert payout == 7780
    assert "三連複的中" in note
    assert "3連単8→9→16的中" in note
