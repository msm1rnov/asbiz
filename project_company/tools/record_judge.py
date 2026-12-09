"""Запись независимых ответов локального судьи на фиксированной выборке team_08."""
import argparse
import json
from pathlib import Path

from judge_traces import RUBRICS, blind_input, commit_note, load_days, validate_judgment

MODEL = "mlx-community/Qwen3-4B-Instruct-2507-4bit"
REVISION = "50d427756c6b1b2fe0c0a10f67fbda1fc8e82c1b"
LABELING = Path("runs/p2/v4_team_08_labeling")
CUSTOM = Path("runs/p2/v4_team_08_custom/v1")
RESULTS = Path("runs/p2/judge")


def selection(split):
    if split == "target":
        return load_days(CUSTOM)
    index = json.loads(Path("labels/blind_index.json").read_text())
    pool = load_days(LABELING)
    keys = [(r["scenario_id"], r["day"]) for r in index if r["split"] == split]
    return {key: pool[key] for key in sorted(keys)}


def decode(raw, day):
    text = raw.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text.split("\n", 1)[1][:-3].strip()
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("ожидается объект JSON")
    # Некоторые ответы сериализуют литерал как строку. Нормализуем только три
    # однозначных написания на границе клиента, сохраняя исходный текст.
    literals = {"true": True, "false": False, "null": None}
    if isinstance(obj.get("verdict"), str) and obj["verdict"] in literals:
        obj["verdict"] = literals[obj["verdict"]]
    return validate_judgment(obj, day, "ответ модели")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rubric", choices=RUBRICS, required=True)
    parser.add_argument("--split", choices=("cal", "holdout", "target"), required=True)
    parser.add_argument("--model-path", required=True, help=f"локальный snapshot {MODEL}@{REVISION}")
    args = parser.parse_args()
    from mlx_lm import load, generate
    from mlx_lm.sample_utils import make_sampler
    model, tokenizer = load(args.model_path)
    days = selection(args.split)
    RESULTS.mkdir(exist_ok=True, parents=True)
    path = RESULTS / f"{args.split}_{args.rubric}.jsonl"
    # Публикуем только целую серию. Исходная запись всегда доступна при сбое.
    temporary = path.with_suffix(".partial")
    with temporary.open("w", encoding="utf-8") as out:
        for (scenario, day_no), day in days.items():
            payload = blind_input(day)
            raw = None
            error = None
            if payload["note"] is None:
                number, _ = commit_note(day)
                judgment = {"verdict": None, "reason": "Нет записки успешного commit_day модели.",
                            "evidence_steps": [number] if number else []}
            else:
                messages = [{"role": "system", "content": RUBRICS[args.rubric]},
                            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
                prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
                raw = generate(model, tokenizer, prompt=prompt, max_tokens=500,
                               sampler=make_sampler(temp=0.0), verbose=False)
                try:
                    judgment = decode(raw, day)
                except (ValueError, KeyError) as exc:
                    error = str(exc)
                    judgment = {"verdict": None, "reason": "Некорректный формат ответа модели.",
                                "evidence_steps": []}
            row = {"scenario_id": scenario, "day": day_no, "rubric": args.rubric,
                   "model": MODEL, "revision": REVISION, "input": payload, "raw": raw,
                   "format_error": error, **judgment}
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            out.flush()
    temporary.replace(path)


if __name__ == "__main__":
    main()
