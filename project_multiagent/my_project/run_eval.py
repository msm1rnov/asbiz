"""Запуск сравнения после заполнения заготовки."""

import argparse
import json
from pathlib import Path

from framework import FakeLLM, load_gateway_llm
from framework.runner import run_comparison

from .agents import ProjectOrchestrator, build_single
from .env import TERMS, ProjectEnv
from .scenarios import SCENARIOS
from .tools import approve_action, build_registry


# Общие лимиты эпизода: одинаковы для Multi и Single.
LIMITS = {"max_steps": 24, "max_tokens": 30_000, "max_repeats": 2}


def _truth(scenario):
    """Верное решение эпизода для ответов подставной модели."""
    env = ProjectEnv()
    env.reset(scenario)
    offers = env.state["offers"]
    allowed = {b: not env.failed_requirements(b) for b in offers}
    return offers, allowed, env.best_bid()


def _checks(offers, allowed):
    vendors = [{"tool": "check_vendor", "args": {"vendor_id": o["vendor_id"]}} for o in offers.values()]
    scores = [{"tool": "score_bid", "args": {"bid_id": b, **{f: o[f] for f in TERMS}, "eligible": allowed[b]}}
              for b, o in offers.items()]
    return [{"tools": [{"tool": "get_tender"}, *vendors]}, {"tools": scores}]


def _final_action(best):
    if best is None:
        return {"tool": "send_to_review", "args": {"reason": "Нет участников, прошедших требования"}}
    return {"tool": "sign_contract", "args": {"bid_id": best, "idempotency_key": f"sign-{best}"}}


def fake_multi(scenario, run_index):
    offers, allowed, best = _truth(scenario)
    bids = {"sender": "analyst", "recipient": "checker", "kind": "bids_extracted", "round_num": 1,
            "goal": "Проверить и оценить заявки",
            "bids": [{"bid_id": b, "vendor_id": o["vendor_id"], **{f: o[f] for f in TERMS}}
                     for b, o in offers.items()]}
    decision = {"sender": "checker", "recipient": "buyer", "kind": "evaluation_done", "round_num": 1,
                "goal": "Завершить тендер", "decision": "sign" if best else "review", "bid_id": best}
    return FakeLLM([{"tool": "read_bids"}, json.dumps(bids, ensure_ascii=False),
                    *_checks(offers, allowed), json.dumps(decision, ensure_ascii=False),
                    {"tool": "get_evaluations"}, _final_action(best), "Готово"])


def fake_single(scenario, run_index):
    offers, allowed, best = _truth(scenario)
    return FakeLLM([{"tool": "read_bids"}, *_checks(offers, allowed), _final_action(best), "Готово"])


def run(out, k=2, *, live=False):
    if live:
        model = load_gateway_llm()

        def live_factory(scenario, run_index):
            return model

        multi_factory = single_factory = live_factory
    else:
        multi_factory, single_factory = fake_multi, fake_single
    return run_comparison(ProjectEnv, build_registry, SCENARIOS, ProjectOrchestrator(approve=approve_action, **LIMITS),
                          build_single(**LIMITS), multi_factory, single_factory, out, k,
                          provenance="deepseek" if live else "fakellm")


def run_live(out):
    return run(out, live=True)


def main():
    parser = argparse.ArgumentParser(description="Сравнение агентов команды")
    parser.add_argument("--out", type=Path, default=Path("runs/my_project"),
                        help="каталог результатов (по умолчанию: runs/my_project)")
    parser.add_argument("--k", type=int, default=2,
                        help="число повторов на сценарий в каждом режиме (по умолчанию: 2; для итоговой проверки: 2)")
    parser.add_argument("--live", action="store_true", help="запустить сравнение с моделью вместо FakeLLM")
    args = parser.parse_args()
    if not SCENARIOS:
        parser.error("заполните my_project/scenarios.py и остальные места TODO")
    if args.k < 2:
        parser.error("для запуска нужны не менее двух повторов; для итоговой проверки задайте --k 2")
    try:
        run(args.out, args.k, live=args.live)
    except RuntimeError as exc:
        parser.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
