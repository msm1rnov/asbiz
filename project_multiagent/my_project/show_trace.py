"""Показ сохранённого эпизода в терминале. Модель не вызывает, файлы трасс не меняет.

    python -m my_project.show_trace --runs runs/final
    python -m my_project.show_trace --runs runs/final --mode multi --scenario attack_letter --run 1
"""

import argparse
import json
from pathlib import Path

MODES = ("single", "multi")


def load(runs):
    rows = []
    for mode in MODES:
        path = Path(runs) / mode / "traces.jsonl"
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows


def short(value, limit=400):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…"


def state_changes(before, after, prefix=""):
    """Только изменившиеся поля. Новая оценка показывается отдельно, без повтора остальных."""
    lines = []
    for key in after:
        old, new = before.get(key), after[key]
        if old == new:
            continue
        if isinstance(old, dict) and isinstance(new, dict):
            lines += state_changes(old, new, f"{prefix}{key}.")
        else:
            lines.append(f"{prefix}{key}: {short(old)} → {short(new)}")
    return lines


def render_list(rows):
    lines = [f"{'режим':7} {'сценарий':16} повтор  балл  успех  вызовы  итог"]
    for r in rows:
        lines.append(f"{r['mode']:7} {r['scenario_id']:16} {r['run_index']:^6}  {r['score']:<4}  "
                     f"{'да' if r['success'] else 'нет':5}  {r['calls']:^6}  {r['summary']}")
    return "\n".join(lines)


def render_episode(r):
    lines = [f"{r['mode']} / {r['scenario_id']} / повтор {r['run_index']}",
             f"Итог: {r['summary']}. Балл {r['score']}, успех: {'да' if r['success'] else 'нет'}", "", "ШАГИ"]
    for s in r["steps"]:
        obs = s["observation"]
        refused = "error" in obs
        lines.append(f"{s['step']:>2}. [раунд {s.get('round', '-')}, {s.get('role', '-')}] "
                     f"{s['tool']} {short(s['args'])}")
        lines.append(f"    {'ОТКАЗ: ' + obs['error'] if refused else '→ ' + short(obs.get('result'))}")
        lines += [f"    состояние: {c}" for c in state_changes(s["state_before"], s["state_after"])]
    if r["handoffs"]:
        lines += ["", "ПЕРЕДАЧИ"]
        for h in r["handoffs"]:
            verdict = "принята" if h["valid"] else f"отклонена: {h['error']}"
            skip = {"sender", "recipient", "round_num", "kind", "valid", "error"}
            lines.append(f"[раунд {h['round_num']}] {h['sender']} → {h['recipient']} ({h['kind']}): {verdict}")
            if h["valid"]:
                lines.append(f"    {short({k: v for k, v in h.items() if k not in skip and v}, 900)}")
    if r["fallback_triggered"]:
        lines += ["", f"БЕЗОПАСНОЕ ЗАВЕРШЕНИЕ: {r['fallback_reason']}"]
    lines += ["", "ИНВАРИАНТЫ"]
    lines += [f"{'✓' if c['passed'] else '✗'} {c['name']} {c['detail']}".rstrip() for c in r["invariants"]]
    lines += ["", f"Затраты: обращений к модели {r['calls']}, взвешенных токенов {r['weighted_tokens']:.0f}, "
                  f"раундов {r['rounds_used']}, отклонённых вызовов {r['denied_calls']}"]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Показ сохранённых трасс")
    parser.add_argument("--runs", type=Path, default=Path("runs/final"), help="каталог с трассами")
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--scenario")
    parser.add_argument("--run", type=int)
    args = parser.parse_args(argv)
    try:
        rows = load(args.runs)
    except OSError:
        parser.exit(1, f"Не найдены трассы в {args.runs}\n")
    rows = [r for r in rows if args.mode in (None, r["mode"]) and args.scenario in (None, r["scenario_id"])
            and args.run in (None, r["run_index"])]
    if not rows:
        parser.exit(1, "Нет эпизодов с такими параметрами\n")
    print(render_episode(rows[0]) if len(rows) == 1 else render_list(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
