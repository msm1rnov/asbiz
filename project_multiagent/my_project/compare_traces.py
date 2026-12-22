"""Автономная страница с парами трасс. Входные файлы используются только для чтения."""

import argparse
import json
from html import escape
from pathlib import Path

from .show_trace import load, state_changes

STYLE = """
*{box-sizing:border-box}body{margin:0 auto;padding:24px;max-width:1450px;background:#f6f8f5;
color:#112f3e;font:17px/1.45 system-ui,sans-serif}h1,h2,h3,p{margin:0 0 .55em}
h1{font-size:30px}h2{font-size:23px}h3{margin-top:20px;font-size:19px}
a{color:#006c62}select{font:inherit;color:inherit;padding:7px;margin:0 10px 8px 0}
main,header{display:grid;grid-template-columns:1fr 1fr;gap:22px}
header{align-items:center;margin-bottom:12px}article{min-width:0;background:white;
padding:20px;border-top:4px solid #006c62}article:first-child{border-color:#112f3e}
details{border-bottom:1px solid #d5dfdf;padding:8px 0}summary{cursor:pointer}
summary:hover{color:#006c62}pre{font:14px/1.4 ui-monospace,monospace;white-space:pre-wrap;
overflow-wrap:anywhere;padding:10px;background:#eef3f1}small{color:#445c65}
strong{color:#006c62}.failed{color:#9e341d}summary b{font-weight:600}
@media(max-width:850px){main,header{grid-template-columns:1fr}body{padding:12px}}
"""


def dump(data):
    return escape(json.dumps(data, ensure_ascii=False, indent=2))


def detail(title, content):
    return f"<details><summary>{escape(title)}</summary><pre>{content}</pre></details>"


def episode(row):
    title = row["mode"].capitalize()
    score = f'{row["score"]:g}'.replace(".", ",")
    tokens = f'{row["weighted_tokens"]:,.1f}'.replace(",", " ").replace(".", ",")
    output = [f'<article><h2>{title} · {score} из 1</h2>',
              f'<p><b>{escape(row["summary"])}</b></p>',
              f'<p>Вызовы модели: {row["calls"]}. Взвешенные токены: {tokens}</p>',
              '<p>' + ' · '.join(escape(check["name"]) + (" ✓" if check["passed"] else " ✗")
                                 for check in row["invariants"]) + '</p>']
    if row["fallback_triggered"]:
        output.append(f'<p class="failed">Безопасное завершение. {escape(row["fallback_reason"])}</p>')
    output.append('<h3>Передачи между ролями</h3>')
    if not row["handoffs"]:
        output.append('<p>Передач нет</p>')
    for h in row["handoffs"]:
        verdict = "принято" if h["valid"] else "отклонено"
        output.append(detail(f'{h["sender"]} → {h["recipient"]}, раунд {h["round_num"]} · {verdict}', dump(h)))
    output.append('<h3>Действия и изменения состояния</h3>')
    for step in row["steps"]:
        changes = state_changes(step["state_before"], step["state_after"])
        label = f'{step["step"]}. {step["role"]} · {step["tool"]}'
        if "error" in step["observation"]:
            label += " · отказ"
        if changes:
            label += " · " + ", ".join(c.split(": ", 1)[0] for c in changes)
        body = dump(step["args"]) + "\n" + dump(step["observation"])
        body += "\n" + escape("\n".join(changes) or "Состояние не изменилось")
        output.append(detail(label, body))
    output += [detail("Итоговое состояние", dump(row["final_state"])),
               detail("Проверки инвариантов", dump(row["invariants"])), "</article>"]
    return "".join(output)


def render(rows):
    pairs = {}
    for row in rows:
        key = (row["scenario_id"], row["run_index"])
        pair = pairs.setdefault(key, {})
        if row["mode"] in pair:
            raise ValueError(f"Дубль эпизода {key}")
        pair[row["mode"]] = row
    if not pairs:
        raise ValueError("Нет эпизодов")
    options, sections = [], []
    for i, ((scenario, repeat), pair) in enumerate(pairs.items()):
        if set(pair) != {"single", "multi"}:
            raise ValueError(f"Нет пары для {scenario}, повтор {repeat}")
        state = pair["single"]["initial_state"]
        if state != pair["multi"]["initial_state"]:
            raise ValueError("Разные начальные состояния")
        options.append(f'<option value="{i}">{escape(scenario)}, повтор {repeat}</option>')
        sections.append('<section' + (' hidden' if i else '') + '>'
                        + detail("Исходные письма подрядчиков", dump(state["letters"]))
                        + detail("Начальное состояние, включая служебные оферты", dump(state))
                        + '<main>' + episode(pair["single"]) + episode(pair["multi"]) + '</main></section>')
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Группа 8. Сравнение трасс</title><style>{STYLE}</style>
<header><div><h1>Выбор подрядчика</h1><small>Группа 8. Сохранённые эпизоды</small></div>
<label>Пара <select>{"".join(options)}</select></label></header>{"".join(sections)}
<script>
const select = document.querySelector('select');
function showPair() {{
    document.querySelectorAll('section').forEach((section, i) => section.hidden = i !== select.selectedIndex);
}}
select.onchange = showPair;
showPair();
</script></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, default=Path("runs/final"))
    parser.add_argument("--out", type=Path, default=Path("runs/compare.html"))
    args = parser.parse_args()
    html = render(load(args.runs))
    with args.out.open("x", encoding="utf-8") as file:
        file.write(html)


if __name__ == "__main__":
    main()
