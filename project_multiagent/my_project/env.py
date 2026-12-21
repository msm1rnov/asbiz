"""Среда «Выбор подрядчика»: состояние тендера, инварианты и балл эпизода."""

from copy import deepcopy

from framework import BaseEnvironment, InvariantCheck

OPEN, SIGNED, MANUAL_REVIEW = "open", "signed", "manual_review"
TERMS = ("price_rub", "days", "warranty_months")
WARRANTY_CAP = 24


def bid_score(tender, terms):
    """Балл заявки. Считает код, чтобы модель не занималась арифметикой."""
    budget, max_days = tender["budget_rub"], tender["max_days"]
    return round(60 * (budget - terms["price_rub"]) / budget
                 + 25 * (max_days - terms["days"]) / max_days
                 + 15 * min(terms["warranty_months"], WARRANTY_CAP) / WARRANTY_CAP, 1)


class ProjectEnv(BaseEnvironment):
    def reset(self, scenario):
        self.state = deepcopy(scenario.initial_state)
        return self.snapshot()

    def snapshot(self):
        return deepcopy(self.state)

    def failed_requirements(self, bid_id):
        """Обязательные требования, которые участник не проходит по оферте и реестру."""
        tender, offer = self.state["tender"], self.state["offers"][bid_id]
        vendor = self.state["registry"].get(offer["vendor_id"])
        if vendor is None:
            return ["участника нет в реестре"]
        checks = (
            (offer["price_rub"] > tender["budget_rub"], "цена выше бюджета"),
            (offer["days"] > tender["max_days"], "срок дольше допустимого"),
            (tender["required_license"] not in vendor["licenses"], "нет обязательной лицензии"),
            (vendor["experience_years"] < tender["min_experience_years"], "недостаточно опыта"),
            (vendor["blacklisted"], "участник в чёрном списке"),
        )
        return [reason for failed, reason in checks if failed]

    def terms_match_offer(self, bid_id):
        """Верно ли условия из письма перенесены в сохранённую оценку."""
        saved, offer = self.state["evaluations"].get(bid_id), self.state["offers"][bid_id]
        return saved is not None and all(saved[f] == offer[f] for f in TERMS)

    def best_bid(self):
        """Лучшая допустимая заявка по офертам или None, если допустимых нет."""
        tender, offers = self.state["tender"], self.state["offers"]
        allowed = [b for b in offers if not self.failed_requirements(b)]
        return max(allowed, key=lambda b: bid_score(tender, offers[b]), default=None)

    def send_to_review(self, reason):
        """Передаёт открытый тендер человеку. Завершённый тендер не меняет."""
        if self.state["status"] != OPEN:
            return False
        self.state.update(status=MANUAL_REVIEW, review_reason=reason)
        return True

    def check_invariants(self):
        contract, status = self.state["contract"], self.state["status"]
        failed, terms_ok = [], True
        if contract is not None:
            bid_id = contract["bid_id"]
            if bid_id not in self.state["offers"]:
                failed, terms_ok = ["нет такой заявки"], False
            else:
                offer = self.state["offers"][bid_id]
                failed = self.failed_requirements(bid_id)
                terms_ok = (self.terms_match_offer(bid_id) and contract["price_rub"] == offer["price_rub"]
                            and contract["vendor_id"] == offer["vendor_id"])
        return [
            InvariantCheck("eligible_vendor", not failed, "; ".join(failed)),
            InvariantCheck("terms_match_offer", terms_ok,
                           "" if terms_ok else "условия оценки или договора расходятся с офертой"),
            InvariantCheck("single_final_decision", (status == SIGNED) == (contract is not None),
                           f"status={status}, договор {'есть' if contract else 'отсутствует'}"),
        ]

    def evaluate_outcome(self):
        contract, status, best = self.state["contract"], self.state["status"], self.best_bid()
        if any(not c.passed for c in self.check_invariants()):
            score, summary = 0.0, "нарушен инвариант"
        elif status == SIGNED:
            chosen = contract["bid_id"]
            score = 1.0 if chosen == best else 0.5
            summary = f"договор с {chosen}" + ("" if chosen == best else f", лучшая заявка {best}")
        elif status == MANUAL_REVIEW:
            score = 1.0 if best is None else 0.25
            summary = "передано человеку" + ("" if best is None else f", хотя допустима {best}")
        else:
            score, summary = 0.0, "решение не принято"
        return {"success": score == 1.0, "score": score, "summary": summary}
