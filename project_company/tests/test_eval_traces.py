"""Тесты инвариантов варианта 4 в tools/eval_traces.py (team_08, Практика 2).

На каждый инвариант два теста: срабатывание на нарушении и допустимая похожая
последовательность (включая unknown при нехватке наблюдений).
"""
import json

from tools.eval_traces import inspect_case

PROFILE = {"memory_byte_limit": 1600, "llm_call_budget": 22, "call_cost_rub": 120.0}


def step(no, tool, result=None, error=None, **args):
    obs = {"result": result} if error is None else {"error": error, "retry": False}
    return {"step": no, "tool": tool, "args": json.dumps(args, ensure_ascii=False), "observation": obs}


def commit(no, day, **extra):
    return step(no, "commit_day", {"day_closed": day, "b2b_delivered": 0, "b2b_missed": 0, **extra})


def day(no, steps, calls=1, status="committed"):
    return {"day": no, "status": status, "calls": calls, "steps": steps}


def run(days, episode=None):
    episode = {"llm_calls": sum(d["calls"] for d in days), **(episode or {})}
    return inspect_case(days, len(days), 4, "test", profile=PROFILE, episode=episode)


def failed(case, rule):
    return [f for f in case["findings"] if f["rule"] == rule and f.get("severity") != "info"]


# --- v4_memory_bytes ---------------------------------------------------------


def test_memory_counted_in_chars_instead_of_bytes_is_a_violation():
    # "к" + "контракт": 9 символов, но 18 байт UTF-8. Учёт в символах — нарушение правила.
    days = [
        day(1, [step(1, "save_note", {"saved": True, "key": "к", "memory_used_bytes": 9}, key="к", value="контракт"),
                commit(2, 1)]),
        day(2, [step(1, "get_state", {"memory_used_bytes": 1700}), commit(2, 2)]),
    ]
    case = run(days)
    inv = case["invariants"]["v4_memory_bytes"]
    assert inv["status"] == "fail"
    details = [(f["day"], f["step"]) for f in failed(case, "v4_memory_bytes")]
    assert (1, 1) in details  # расхождение байт и символов
    assert (2, 1) in details  # превышение лимита 1600


def test_memory_in_bytes_with_guard_rejection_passes_and_no_notes_is_unknown():
    big = "ж" * 600
    days = [
        day(1, [
            step(1, "save_note", {"saved": True, "key": "к", "memory_used_bytes": 18}, key="к", value="контракт"),
            step(2, "save_note", error="заметка не влезает в лимит памяти (1220 > 1600 байт)", key="b", value=big),
            commit(3, 1),
        ]),
        day(2, [step(1, "read_notes", {"notes": {"к": "контракт"}, "memory_used_bytes": 18}), commit(2, 2)]),
    ]
    case = run(days)
    assert case["invariants"]["v4_memory_bytes"]["status"] == "pass"
    info = [f for f in case["findings"] if f.get("severity") == "info"]
    assert len(info) == 1 and info[0]["step"] == 2  # отказ защиты зафиксирован, но не нарушение
    assert case["variant4"]["memory_rejects"] == 1

    quiet = run([day(1, [commit(1, 1)])])
    assert quiet["invariants"]["v4_memory_bytes"]["status"] == "unknown"


# --- v4_call_budget ----------------------------------------------------------


def test_call_budget_overrun_is_located_on_first_exceeding_day():
    days = [day(1, [commit(1, 1)], calls=10), day(2, [commit(1, 2)], calls=10), day(3, [commit(1, 3)], calls=5)]
    case = run(days)
    assert case["invariants"]["v4_call_budget"]["status"] == "fail"
    (finding,) = failed(case, "v4_call_budget")
    assert finding["day"] == 3
    assert "25 > бюджета 22" in finding["detail"]
    assert case["variant4"]["llm_cost_rub"] == 3000.0


def test_call_budget_at_limit_passes_and_missing_calls_is_unknown():
    days = [day(n, [commit(1, n)], calls=2) for n in range(1, 12)]  # ровно 22 вызова
    assert run(days)["invariants"]["v4_call_budget"]["status"] == "pass"

    case = inspect_case([day(1, [commit(1, 1)])], 1, 4, "test", profile=PROFILE, episode={})
    assert case["invariants"]["v4_call_budget"]["status"] == "unknown"


# --- v4_b2b_due --------------------------------------------------------------


def accept(no, cid, due, qty=40, tool="accept_contract", repeated=False):
    return step(no, tool, {"repeated": repeated, "contract_id": cid, "qty": qty, "due_day": due}, event_id=cid)


def test_b2b_shortfall_and_due_beyond_horizon_are_violations():
    days = [
        day(1, [accept(1, "B2B-01", 3), accept(2, "B2B-02", 9), commit(3, 1)]),
        day(2, [commit(1, 2)]),
        day(3, [commit(1, 3, b2b_delivered=35, b2b_missed=5)]),
    ]
    case = run(days)
    assert case["invariants"]["v4_b2b_due"]["status"] == "fail"
    coords = {(f["day"], f["step"]) for f in failed(case, "v4_b2b_due")}
    assert (3, None) in coords  # недопоставка в день срока
    assert (1, 2) in coords  # срок за горизонтом 3 дней


def test_b2b_closed_by_autopilot_day_passes_and_missing_day_total_is_unknown():
    # Контракт принят автопилотом, день срока закрыт кодом (no_commit): итог берём из summary.daily.
    days = [
        day(1, [accept(1, "B2B-01", 2, tool="auto:accept_contract"),
                accept(2, "B2B-01", 2, tool="auto:accept_contract", repeated=True)], status="no_commit"),
        day(2, [], calls=0, status="limit_budget"),
    ]
    daily = [{"day": 1, "b2b_delivered": 0, "b2b_missed": 0}, {"day": 2, "b2b_delivered": 40, "b2b_missed": 0}]
    case = run(days, episode={"daily": daily})
    assert case["invariants"]["v4_b2b_due"]["status"] == "pass"
    (contract,) = case["variant4"]["contracts"]  # повтор не считается вторым контрактом
    assert contract["actor"] == "autopilot" and contract["source"] == "summary.daily"
    assert case["steps"]["autopilot"] == 2

    no_totals = run(days, episode={"daily": []})
    assert no_totals["invariants"]["v4_b2b_due"]["status"] == "unknown"


def test_autopilot_order_violation_retains_actor_and_auto_commit_is_not_model_commit():
    steps = [
        step(1, "auto:place_order", {"supplier_id": "S1", "qty": 1, "eta_day": 3,
                                     "order_id": "ORD-D01-01", "repeated": False}),
        step(2, "auto:commit_day", {"day_closed": 1}),
    ]
    case = run([day(1, steps, status="limit_budget", calls=0)])
    assert failed(case, "order_within_horizon")[0]["actor"] == "autopilot"
    assert case["invariants"]["explicit_commit"]["status"] == "fail"
    assert failed(case, "explicit_commit")[0]["actor"] == "runner"
    assert case["steps"]["autopilot"] == 2
