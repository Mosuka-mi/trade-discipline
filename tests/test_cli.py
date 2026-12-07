"""CLI 契约测试：退出码、两种输出、stdin、错误路径。

退出码是 CI 的接口，比输出格式更重要——输出改了没人挂，退出码改了下游全挂。
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from trade_discipline.cli import main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"

# 四条规则同时命中：10+15+25+5 = 55；追高类封顶 30 → 扣 55 → score 45 → violation
VIOLATION = {
    "trade": {
        "ts": "2026-03-02T10:00:00+08:00",
        "code": "600519",
        "side": "buy",
        "price": 10.46,
        "qty": 100,
        "position_pct_after": 30.0,
        "snapshot": {
            "day_change": 6.8,
            "day_high": 10.5,
            "day_low": 9.5,
            "captured_at": "2026-03-02T10:00:00+08:00",
        },
    }
}


def test_ok_example_exit_zero(capsys):
    assert main([str(EXAMPLES / "disciplined.json")]) == 0
    assert "100 / 100" in capsys.readouterr().out


def test_risky_example_exit_zero(capsys):
    assert main([str(EXAMPLES / "chase_high.json")]) == 0
    out = capsys.readouterr().out
    assert "70 / 100" in out
    assert "(risky)" in out


def test_panic_example_exit_zero(capsys):
    assert main([str(EXAMPLES / "panic_sell.json")]) == 0
    out = capsys.readouterr().out
    assert "75 / 100" in out
    assert "panic_sell" in out
    assert "no_reason" in out


def test_violation_exit_one(tmp_path, capsys):
    path = tmp_path / "violation.json"
    path.write_text(json.dumps(VIOLATION), encoding="utf-8")
    assert main([str(path)]) == 1
    assert "45 / 100" in capsys.readouterr().out


def test_json_output_is_machine_readable(capsys):
    assert main([str(EXAMPLES / "chase_high.json"), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["score"] == 70
    assert payload["verdict"] == "risky"
    assert [hit["rule"] for hit in payload["hits"]] == ["chase_top", "chase_day_surge", "far_above_ma20"]
    assert payload["ruleset_version"] == "v1"
    assert payload["thresholds"]["max_single_pct"] == 20.0


def test_context_file_overrides(capsys):
    """同一笔交易，换 --context 后分数必须变：这是阈值可配置的唯一证据。"""
    assert main([str(EXAMPLES / "chase_high.json")]) == 0
    assert "70 / 100" in capsys.readouterr().out

    assert main([str(EXAMPLES / "chase_high.json"), "--context", str(EXAMPLES / "rules.json")]) == 0
    out = capsys.readouterr().out
    assert "65 / 100" in out
    assert "no_reason" in out          # min_reason_chars 14 > 12 字


def test_stdin(monkeypatch, capsys):
    raw = (EXAMPLES / "disciplined.json").read_text(encoding="utf-8").encode("utf-8")
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    assert main(["-"]) == 0
    assert "100 / 100" in capsys.readouterr().out


def test_missing_file_exit_two(capsys):
    assert main(["no_such_file.json"]) == 2
    assert "读不到" in capsys.readouterr().err


def test_bad_json_exit_two(tmp_path, capsys):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    assert main([str(path)]) == 2
    assert "不是合法 JSON" in capsys.readouterr().err


def test_bom_input_accepted(tmp_path, capsys):
    """Windows 上 Notepad / PowerShell 写出的 UTF-8 默认带 BOM。"""
    path = tmp_path / "bom.json"
    path.write_text(json.dumps(VIOLATION), encoding="utf-8-sig")
    assert main([str(path)]) == 1
    assert "45 / 100" in capsys.readouterr().out


def test_wrong_envelope_exit_two(tmp_path, capsys):
    path = tmp_path / "bare.json"
    path.write_text(json.dumps({"ts": "2026-03-02T10:00:00+08:00"}), encoding="utf-8")
    assert main([str(path)]) == 2
    assert "trade" in capsys.readouterr().err


@pytest.mark.parametrize(
    "patch",
    [
        {"day_change": float("nan")},                       # 非有限数
        {"day_high": 9.0, "day_low": 10.0},                 # 振幅倒置
        {"captured_at": "2026-03-02T10:00:00"},             # 无时区
    ],
)
def test_invalid_payload_exit_two(tmp_path, capsys, patch):
    payload = json.loads(json.dumps(VIOLATION))
    payload["trade"]["snapshot"].update(patch)
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert main([str(path)]) == 2
    assert capsys.readouterr().err
