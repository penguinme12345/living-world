"""Offline tests of the benchmark spike's parsing, validation and summaries (no Ollama needed)."""

from __future__ import annotations

import pytest

from tools.spikes import llm_benchmark as lb

MENU = ("A1", "A2", "A3", "A4", "A5", "A6")


@pytest.mark.parametrize(
    ("text", "valid", "action", "error"),
    [
        ('{"action_id": "A3", "reason": "I must know the truth."}', True, "A3", None),
        ('```json\n{"action_id": "A1", "reason": "Safety first."}\n```', True, "A1", None),
        ('Sure! Here is my choice: {"action_id": "A6", "reason": "Wait."} Hope it helps.',
         True, "A6", None),
        ('<think>hmm {"action_id": "A2"}</think>{"action_id": "A5", "reason": "Rumours."}',
         True, "A5", None),
        ('{"action_id": "A7", "reason": "x"}', False, "A7", "action_not_in_menu"),
        ('{"action_id": "a3", "reason": "x"}', False, "a3", "action_not_in_menu"),  # strict
        ('{"action_id": " A3", "reason": "x"}', False, " A3", "action_not_in_menu"),
        ('{"action_id": "A3"}', False, "A3", "missing_reason"),
        ('{"action_id": "A3", "reason": "   "}', False, "A3", "missing_reason"),
        ('{"action": "A3", "reason": "x"}', False, None, "missing_action_id"),
        ('{"action_id": 3, "reason": "x"}', False, None, "missing_action_id"),
        ('["A3"]', False, None, "no_json"),
        ('{"action_id": "A3", "reason": "trunc', False, None, "no_json"),
        ("I choose A3.", False, None, "no_json"),
        ("", False, None, "no_json"),
    ],
)  # fmt: skip
def test_validate_reply(text: str, valid: bool, action: str | None, error: str | None) -> None:
    check = lb.validate_reply(text, MENU)
    assert (check.valid, check.action_id, check.error) == (valid, action, error)


def test_one_sentence() -> None:
    assert lb.is_one_sentence("I will wait for the floods to pass.")
    assert lb.is_one_sentence("No full stop at all")
    assert not lb.is_one_sentence("I wait. Then I strike.")


def test_build_request_qwen_gets_think_false_and_schema() -> None:
    s = lb.SCENARIOS[0]
    req = lb.build_request("qwen3:4b", s, seed=7, temperature=0.0, fmt="schema")
    assert req["think"] is False
    assert req["stream"] is False
    assert req["options"]["seed"] == 7 and req["options"]["temperature"] == 0.0
    assert req["format"]["properties"]["action_id"]["enum"] == list(s.menu_ids)
    other = lb.build_request("gemma3:4b", s, seed=7, temperature=0.0, fmt="json")
    assert "think" not in other and other["format"] == "json"
    assert "format" not in lb.build_request("llama3.2:3b", s, seed=1, temperature=0, fmt="none")


def test_scenarios_have_six_unique_actions_and_prompt_mentions_them() -> None:
    for s in lb.SCENARIOS:
        assert len(s.menu_ids) == 6 == len(set(s.menu_ids))
        user = lb.build_messages(s)[1]["content"]
        assert all(f"{a}:" in user for a in s.menu_ids)


def trial(seconds: float, valid: bool, action: str | None = "A1", one: bool = True,
          error: str | None = None) -> lb.TrialResult:  # fmt: skip
    return lb.TrialResult("m", 0, "s", 1, seconds, valid, error, action, "r", one,
                          eval_count=50, eval_seconds=1.0)  # fmt: skip


def test_summarize_and_percentile() -> None:
    trials = [trial(float(i), True) for i in range(1, 10)] + [
        trial(10.0, False, None, False, "no_json")
    ]
    s = lb.summarize(trials)
    assert s["trials"] == 10
    assert s["valid_rate"] == 0.9
    assert s["one_sentence_rate"] == 0.9
    assert s["mean_seconds"] == 5.5
    assert s["p90_seconds"] == 9.0
    assert s["tokens_per_second"] == 50.0
    assert s["errors"] == {"no_json": 1}
    assert s["actions"] == {"A1": 9}
    assert lb.percentile([3.0], 90) == 3.0
    assert lb.summarize([]) == {"trials": 0}


def test_render_markdown_has_row_per_model() -> None:
    run = lb.ModelRun(model="qwen3:4b", available=True, load_seconds=3.2,
                      trials=[trial(2.0, True)])  # fmt: skip
    run.summary = lb.summarize(run.trials)
    md = lb.render_markdown({"trials": 1}, [run, lb.ModelRun(model="gone:1b", available=False)])
    assert "| qwen3:4b | 1 | 100 |" in md
    assert "| gone:1b | - | not available" in md


def test_unreachable_ollama_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert lb.main(["--host", "http://127.0.0.1:9", "--trials", "1"]) == 2
    assert "not reachable" in capsys.readouterr().err
