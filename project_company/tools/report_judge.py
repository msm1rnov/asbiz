"""Сводка слепой разметки, обеих рубрик и применения поправки на custom."""
import argparse
import json
from pathlib import Path

from judge_traces import calibrate, load_days, load_labels, load_recorded, make_report, rate
from record_judge import LABELING, MODEL, REVISION, RESULTS, selection


def human_agreement(a, b):
    # null — отдельная категория человеческого решения. Дополнительно считаем
    # матрицу для совместно двоичных оценок, сравнимую с матрицей судьи.
    n = len(a)
    matches = sum(a[k] == b[k] for k in a)
    marginals = sum(sum(x == c for x in a.values()) * sum(x == c for x in b.values())
                    for c in (True, False, None))
    return {"days": n, "matches": matches, "agreement": rate(matches, n),
            "kappa": rate(matches * n - marginals, n * n - marginals),
            "binary_pairs": calibrate((a[k], b[k]) for k in a)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--human-b", type=Path)
    parser.add_argument("--adjudicated", type=Path, help="решения по всем спорным дням с reason и evidence_steps")
    args = parser.parse_args()
    if args.adjudicated and not args.human_b:
        parser.error("--adjudicated требует --human-b")
    pools = {split: selection(split) for split in ("cal", "holdout", "target")}
    families = [{s.replace("_lab_", "_dev_") for s, _ in days} for days in pools.values()]
    if any(families[i] & families[j] for i, j in ((0, 1), (0, 2), (1, 2))):
        raise ValueError("общая семья сценариев в разных выборках")
    pool = {**pools["cal"], **pools["holdout"]}
    a = load_labels(Path("labels/human_A.jsonl"), load_days(LABELING))
    gold = {k: a[k] for k in pool}
    reviewers = {"status": "ожидается независимая B", "agreement": None, "kappa": None}
    reference = "human_A_only"
    if args.human_b:
        b = load_labels(args.human_b, load_days(LABELING))
        b = {k: b[k] for k in pool}
        reviewers = human_agreement(gold, b)
        disagreements = {k for k in pool if gold[k] != b[k]}
        reviewers["disagreements"] = [{"scenario_id": k[0], "day": k[1], "A": gold[k], "B": b[k]}
                                      for k in sorted(disagreements)]
        reviewers["status"] = "ожидается согласование" if disagreements else "согласовано"
        if args.adjudicated:
            from judge_traces import indexed_rows, validate_judgment
            decisions = {}
            for k, where, row in indexed_rows(args.adjudicated, pool):
                decision = validate_judgment({**row, "verdict": row.get("label")}, pool[k], where)
                if "label" not in row:
                    raise ValueError(f"{where}: пропущено label")
                decisions[k] = {"scenario_id": k[0], "day": k[1], **decision}
            if set(decisions) != disagreements:
                raise ValueError("нужно решение ровно по каждому расхождению")
            gold.update({k: r["verdict"] for k, r in decisions.items()})
            reviewers["resolution"] = list(decisions.values())
            reviewers["status"] = "согласовано"
        if reviewers["status"] == "согласовано":
            reference = "human_consensus"
            Path("labels/consensus.jsonl").write_text("".join(
                json.dumps({"scenario_id": k[0], "day": k[1], "label": v}) + "\n" for k, v in sorted(gold.items())))
    experiments = {}
    for split in ("cal", "holdout"):
        days = pools[split]
        for rubric in ("v0", "v1"):
            name = f"{split}_{rubric}"
            judgments = load_recorded(RESULTS / f"{name}.jsonl", days, days)
            cal = calibrate((gold[k], judgments[k]["verdict"]) for k in days)
            cal["rows"] = [{"scenario_id": k[0], "day": k[1], "label": gold[k], **judgments[k]} for k in days]
            experiments[name] = cal
    cal_days, target = pools["cal"], pools["target"]
    applied = make_report(cal_days, {k: gold[k] for k in cal_days},
                          load_recorded(RESULTS / "cal_v1.jsonl", cal_days, cal_days),
                          target, load_recorded(RESULTS / "target_v1.jsonl", target, target),
                          MODEL, "v1")["target"]
    applied["abstention_rate"] = rate(applied["abstained"], applied["total"])
    print(json.dumps({"model": MODEL, "revision": REVISION, "reference": reference,
                      "human": reviewers, "experiments": experiments, "target": applied},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
