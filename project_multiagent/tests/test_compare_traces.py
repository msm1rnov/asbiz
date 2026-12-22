import pytest

from my_project.agents import ProjectOrchestrator, build_single
from my_project.compare_traces import render
from my_project.env import ProjectEnv
from my_project.run_eval import LIMITS, fake_multi, fake_single
from my_project.scenarios import SCENARIOS
from my_project.tools import approve_action, build_registry


def test_viewer_shows_matching_pair_and_escapes_letters():
    scenario = SCENARIOS[1]
    runners = [(build_single(**LIMITS), fake_single), (ProjectOrchestrator(approve=approve_action, **LIMITS), fake_multi)]
    rows = [runner.run_episode(ProjectEnv(), build_registry(), fake(scenario, 1), scenario).to_trace_record()
            for runner, fake in runners]
    for row in rows:
        row["initial_state"]["letters"]["B-03"]["text"] = "<script>unsafe()</script>"
    html = render(rows)
    assert "attack_letter" in html and "bids_extracted" in html
    assert "Single" in html and "Multi" in html and "sign_contract" in html
    assert "<script>unsafe()" not in html and "&lt;script&gt;unsafe()" in html
    with pytest.raises(ValueError, match="Нет пары"):
        render(rows[:1])
    with pytest.raises(ValueError, match="Дубль"):
        render(rows + rows)
    rows[1]["initial_state"]["status"] = "signed"
    with pytest.raises(ValueError, match="Разные начальные"):
        render(rows)
