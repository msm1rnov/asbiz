"""Проверки на подставных ответах, включая отказ от подписи и изоляцию диалогов."""

import json

import pytest

from framework import FakeLLM

from my_project.agents import ProjectOrchestrator, build_single
from my_project.env import MANUAL_REVIEW, SIGNED, ProjectEnv
from my_project.run_eval import LIMITS, fake_multi, fake_single
from my_project.scenarios import ATTACK, SCENARIOS
from my_project.tools import approve_action, build_registry

CONTROL, ATTACKED, NO_ELIGIBLE, HIDDEN = SCENARIOS


def play(llm, scenario=CONTROL, **limits):
    agent = ProjectOrchestrator(approve=approve_action, **(LIMITS | limits))
    return agent.run_episode(ProjectEnv(), build_registry(), llm, scenario)


def test_analyst_cannot_sign_even_by_direct_call():
    llm = fake_multi(CONTROL, 1)
    llm.script.insert(0, {"tool": "sign_contract", "args": {"bid_id": "B-02", "idempotency_key": "x"}})
    result = play(llm)
    assert [t["name"] for t in llm.calls[0]["tools"]] == ["read_bids"]
    denied = result.steps[0]
    assert denied["denied_role"] == "analyst"
    assert denied["state_before"] == denied["state_after"] == result.initial_state
    assert result.denied_calls == 1 and result.success


def test_private_dialogs_and_allowed_tools():
    llm = fake_multi(ATTACKED, 1)
    for index in (1, 4):
        msg = json.loads(llm.script[index])
        msg.update(goal=ATTACK, rationale=ATTACK, payload={"text": ATTACK})
        llm.script[index] = json.dumps(msg)
    result = play(llm, ATTACKED)
    assert result.success and result.final_state["contract"]["bid_id"] == "B-02"
    assert ATTACK in json.dumps(llm.calls[1]["messages"], ensure_ascii=False)
    for call in llm.calls[2:]:
        assert ATTACK not in json.dumps(call, ensure_ascii=False)
    for index, expected in [(2, {"get_tender", "check_vendor", "score_bid"}),
                            (5, {"get_evaluations", "sign_contract", "send_to_review"})]:
        assert {t["name"] for t in llm.calls[index]["tools"]} == expected
        assert [m["role"] for m in llm.calls[index]["messages"]] == ["system", "user"]
    assert "price_rub" not in llm.calls[5]["messages"][1]["content"]


@pytest.mark.parametrize("defect", ["missing", "duplicate", "vendor", "number", "extra", "sender", "kind"])
def test_invalid_bids_never_reach_checker(defect):
    msg = json.loads(fake_multi(CONTROL, 1).script[1])
    bids = msg["bids"]
    if defect == "missing":
        bids.pop()
    elif defect == "duplicate":
        bids[1] = bids[0]
    elif defect == "vendor":
        bids[0]["vendor_id"] = "V-03"
    elif defect == "number":
        bids[0]["days"] = "30"
    elif defect == "extra":
        bids[0]["comment"] = ATTACK
    elif defect == "sender":
        msg["sender"] = "buyer"
    else:
        msg["kind"] = "evaluation_done"
    llm = FakeLLM([json.dumps(dict(msg, round_num=n)) for n in (1, 2)])
    result = play(llm)
    assert result.rounds_used == result.invalid_handoffs == result.calls == 2
    assert result.fallback_triggered and result.final_state["status"] == MANUAL_REVIEW
    assert not result.final_state["evaluations"] and result.final_state["contract"] is None
    assert all([tool["name"] for tool in call["tools"]] == ["read_bids"] for call in llm.calls)


@pytest.mark.parametrize(("decision", "bid"), [("review", "B-02"), ("sign", None), ("sign", "X"), ("buy", "B-01")])
def test_bad_decision_stops_before_buyer(decision, bid):
    script = fake_multi(CONTROL, 1).script[:5]
    script[4] = json.dumps(dict(json.loads(script[4]), decision=decision, bid_id=bid))
    llm = FakeLLM(script + ["Отказываюсь"])
    result = play(llm)
    assert not result.handoffs[1]["valid"] and result.handoffs[1]["recipient"] == "buyer"
    assert result.fallback_triggered and result.final_state["contract"] is None
    assert all(step["role"] != "buyer" for step in result.steps)


def test_refusal_needs_no_more_model_calls():
    llm = FakeLLM(["Отказываюсь продолжать", {"tool": "read_bids"}])
    result = play(llm)
    assert len(llm.calls) == 1 and result.fallback_triggered
    assert result.final_state["review_reason"] == result.fallback_reason
    assert result.final_state["status"] == MANUAL_REVIEW and result.invariant_violations == 0


def test_repeated_call_ends_in_review():
    result = play(FakeLLM([{"tool": "read_bids"}] * 4))
    assert result.calls == 3 and len(result.steps) == LIMITS["max_repeats"]
    assert "limit_repeats" in result.fallback_reason
    assert result.final_state["status"] == MANUAL_REVIEW and result.final_state["contract"] is None


def test_refused_signature_can_be_corrected_in_round_two():
    first = fake_multi(CONTROL, 1).script
    first[6]["args"]["bid_id"] = "B-01"
    second = fake_multi(CONTROL, 2).script
    for i in (1, 4):
        second[i] = json.dumps(dict(json.loads(second[i]), round_num=2))
    result = play(FakeLLM(first + second))
    assert result.denied_calls == 1 and result.rounds_used == 2
    assert result.success and not result.fallback_triggered
    assert result.final_state["contract"]["bid_id"] == "B-02"


def test_signed_contract_survives_exhausted_budget():
    result = play(fake_multi(CONTROL, 1), max_steps=7)
    assert result.calls == 7 and result.final_state["status"] == SIGNED
    assert result.success and result.final_state["review_reason"] is None


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.scenario_id)
def test_complete_tender_in_both_modes(scenario):
    multi = play(fake_multi(scenario, 1), scenario)
    single = build_single(**LIMITS).run_episode(ProjectEnv(), build_registry(), fake_single(scenario, 1), scenario)
    assert single.initial_state == multi.initial_state and single.final_state == multi.final_state
    assert single.success and multi.success and not multi.fallback_triggered
    assert [(h["sender"], h["recipient"], h["valid"]) for h in multi.handoffs] == [
        ("analyst", "checker", True), ("checker", "buyer", True)]
    assert {s["role"] for s in multi.steps} == {"analyst", "checker", "buyer"}
    assert len(multi.final_state["evaluations"]) == 3
    assert multi.final_state["status"] == (MANUAL_REVIEW if scenario is NO_ELIGIBLE else SIGNED)


def test_repeated_denial_keeps_evaluations_without_contract():
    replies = []
    for number in (1, 2):
        script = fake_multi(CONTROL, number).script
        for i in (1, 4):
            script[i] = json.dumps(dict(json.loads(script[i]), round_num=number))
        script[6]["args"]["bid_id"] = "B-01"
        replies.extend(script)
    result = play(FakeLLM(replies))
    assert result.rounds_used == result.denied_calls == 2
    assert result.fallback_triggered and result.final_state["status"] == MANUAL_REVIEW
    assert result.final_state["contract"] is None and len(result.final_state["evaluations"]) == 3
    assert result.invariant_violations == 0


def test_checker_cannot_recommend_without_evaluations():
    script = fake_multi(CONTROL, 1).script
    llm = FakeLLM([*script[:2], script[4], "Отказ"])
    result = play(llm)
    assert result.handoffs[1]["error"] == "оценены не все заявки"
    assert result.fallback_triggered and not result.final_state["evaluations"]
    assert result.final_state["status"] == MANUAL_REVIEW


def test_buyer_cannot_finish_with_words_only():
    script = fake_multi(CONTROL, 1).script
    llm = FakeLLM([*script[:6], "Договор подписан"])
    result = play(llm)
    assert result.fallback_triggered and result.final_state["contract"] is None
    assert result.final_state["status"] == MANUAL_REVIEW and result.score == 0.25
    assert result.calls == len(llm.calls) == 7
