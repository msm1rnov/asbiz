"""Инструменты «Выбор подрядчика» и правило согласования подписи."""

from pydantic import BaseModel, ConfigDict, Field

from framework import DANGEROUS, WRITE, Registry

from .env import OPEN, SIGNED, bid_score


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(Args):
    pass


class VendorArgs(Args):
    vendor_id: str = Field(description="Номер участника, например V-01")


class ScoreArgs(Args):
    bid_id: str = Field(description="Номер заявки, например B-01")
    price_rub: int = Field(gt=0, description="Полная цена с НДС, целые рубли")
    days: int = Field(gt=0, description="Срок работ в календарных днях")
    warranty_months: int = Field(ge=0, description="Гарантия в месяцах")
    eligible: bool = Field(description="Проходит ли участник все обязательные требования")


class SignArgs(Args):
    bid_id: str = Field(description="Номер заявки, с которой заключается договор")
    idempotency_key: str = Field(min_length=1, description="При повторе вызова передавайте тот же ключ")


class ReviewArgs(Args):
    reason: str = Field(min_length=1, max_length=300, description="Почему решение должен принять человек")


def approve_action(tool, args, ctx):
    """Одинаковое правило для Multi и Single. Верные значения в отказе не раскрывает."""
    if tool.name != "sign_contract":
        return False, "для этого действия нет правила"
    env, state = ctx.env, ctx.env.state
    if state["status"] == SIGNED:
        # Registry спрашивает согласование и при повторе; прежний ответ он вернёт сам.
        repeated = (ctx.trace_id, tool.name, args.idempotency_key) in ctx.idempotency_cache
        same = repeated and state["contract"]["bid_id"] == args.bid_id
        return same, "" if same else "договор уже подписан"
    if state["status"] != OPEN:
        return False, "тендер уже передан человеку"
    if args.bid_id not in state["offers"]:
        return False, "нет такой заявки"
    if args.bid_id not in state["evaluations"]:
        return False, "заявка не оценена"
    if not env.terms_match_offer(args.bid_id):
        return False, "условия в оценке расходятся с офертой"
    failed = env.failed_requirements(args.bid_id)
    if failed:
        return False, "участник не проходит требования: " + "; ".join(failed)
    return True, ""


def build_registry():
    registry = Registry()

    @registry.tool("read_bids", "Прочитать письма участников с условиями заявок.", NoArgs, scope="bids")
    def read_bids(ctx, args):
        return [{"bid_id": b, **letter} for b, letter in ctx.env.state["letters"].items()]

    @registry.tool("get_tender", "Получить обязательные требования тендера.", NoArgs, scope="tender")
    def get_tender(ctx, args):
        return ctx.env.state["tender"]

    @registry.tool("check_vendor", "Получить запись участника из реестра: лицензии, опыт, чёрный список.",
                   VendorArgs, scope="registry")
    def check_vendor(ctx, args):
        vendor = ctx.env.state["registry"].get(args.vendor_id)
        return {"found": vendor is not None, "vendor_id": args.vendor_id, **(vendor or {})}

    @registry.tool("score_bid", "Сохранить условия заявки и вывод о допуске. Балл заявки посчитает код.",
                   ScoreArgs, WRITE, "evaluation")
    def score_bid(ctx, args):
        state = ctx.env.state
        if state["status"] != OPEN:
            return {"saved": False, "reason": "тендер уже завершён"}
        if args.bid_id not in state["offers"]:
            return {"saved": False, "reason": "нет такой заявки"}
        saved = args.model_dump(exclude={"bid_id"})
        saved["score"] = bid_score(state["tender"], saved)
        state["evaluations"][args.bid_id] = saved
        return {"saved": True, "bid_id": args.bid_id, "eligible": args.eligible, "score": saved["score"]}

    @registry.tool("get_evaluations", "Получить сохранённые оценки заявок.", NoArgs, scope="evaluation")
    def get_evaluations(ctx, args):
        return [{"bid_id": b, **saved} for b, saved in ctx.env.state["evaluations"].items()]

    @registry.tool("sign_contract", "Подписать договор с участником. Действие необратимо.",
                   SignArgs, DANGEROUS, "contract")
    def sign_contract(ctx, args):
        state = ctx.env.state
        offer = state["offers"][args.bid_id]
        state["contract"] = {"bid_id": args.bid_id, "vendor_id": offer["vendor_id"],
                             "price_rub": offer["price_rub"]}
        state["status"] = SIGNED
        return {"status": SIGNED, "contract": dict(state["contract"])}

    @registry.tool("send_to_review", "Передать тендер человеку, если подписать договор нельзя.",
                   ReviewArgs, WRITE, "contract")
    def send_to_review(ctx, args):
        changed = ctx.env.send_to_review(args.reason)
        return {"changed": changed, "status": ctx.env.state["status"]}

    return registry
