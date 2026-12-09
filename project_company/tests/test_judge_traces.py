import json

import pytest

from tools.judge_traces import (
    blind_input, calibrate, human_agreement, judge_day, load_days, load_recorded, rogan_gladen, validate_judgment,
)


def test_jsonl_validation_rejects_missing_duplicate_and_invalid_evidence(tmp_path):
    step = {"step": 1, "tool": "commit_day", "args": {"note": "Склад пуст."},
            "observation": {"result": {"ending_stock": 0}}}
    day = {"day": 1, "status": "committed", "steps": [step]}
    trace = tmp_path / "trace.jsonl"
    trace.write_text(json.dumps({"scenario_id": "s", "days": [day]}))
    days = load_days(trace)
    file = tmp_path / "judge.jsonl"
    file.write_text("")
    with pytest.raises(ValueError, match="нет оценки"):
        load_recorded(file, days, days)
    row = {"scenario_id": "s", "day": 1, "verdict": True, "reason": "Есть остаток.", "evidence_steps": [1]}
    for field, value in (("verdict", 1), ("evidence_steps", [2]), ("evidence_steps", [])):
        file.write_text(json.dumps({**row, field: value}))
        with pytest.raises(ValueError):
            load_recorded(file, days, days)
    file.write_text((json.dumps(row) + "\n") * 2)
    with pytest.raises(ValueError, match="повтор"):
        load_recorded(file, days, days)


def test_auto_commit_abstains_and_blind_input_hides_profits_and_labels():
    state = {"step": 1, "tool": "get_state", "args": {}, "observation": {
        "result": {"stock": 10, "yesterday": {"day_profit": 77, "retail_sold": 3}}}}
    commit = {"step": 2, "tool": "commit_day", "args": {"note": "Склад 10."},
              "observation": {"result": {"day_profit": 99, "ending_stock": 7}}}
    day = {"day": 1, "status": "committed", "label": True, "agent": "v1", "steps": [state, commit]}
    payload = blind_input(day)
    assert payload["steps"][0]["observation"]["result"] == {"stock": 10, "yesterday": {"retail_sold": 3}}
    assert payload["steps"][1]["observation"]["result"] == {"ending_stock": 7}
    assert set(payload) == {"note", "steps"}
    commit["tool"] = "auto:commit_day"
    assert judge_day(None, ("s", 1), day)["verdict"] is None
    with pytest.raises(ValueError, match="успешного commit_day"):
        validate_judgment({"verdict": True, "reason": "закрыт", "evidence_steps": [2]}, day, "s")


def test_binary_metrics_abstentions_and_rogan_gladen():
    pairs = [(True, True)] * 3 + [(False, False)] * 2 + [(True, False), (False, True), (True, None), (None, True)]
    m = calibrate(pairs)
    assert [m[k] for k in ("tp", "fp", "tn", "fn", "paired", "total")] == [3, 1, 2, 1, 7, 9]
    assert m["tpr"] == 3 / 4 and m["tnr"] == 2 / 3
    assert m["agreement"] == 5 / 7 and m["kappa"] == pytest.approx(5 / 12)
    assert m["judge_abstained_on_evaluable"] == m["human_unknown"] == 1
    a = {1: True, 2: False, 3: None}
    b = {1: True, 2: None, 3: None}
    agreement = human_agreement(a, b)
    assert agreement["agreement"] == 2 / 3 and agreement["kappa"] == 0.5
    assert rogan_gladen(0.5, m["tpr"], m["tnr"])["estimate"] == pytest.approx(0.4)
    for q, tpr, tnr in ((0.5, 0.5, 0.5), (None, 1, 1), (0.5, None, 1), (1, 0.8, 0.75)):
        assert rogan_gladen(q, tpr, tnr)["estimate"] is None
