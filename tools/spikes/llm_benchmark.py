"""THROWAWAY SPIKE (Plan Step 0): how fast and how reliable are small local LLMs at one
protagonist decision on the RTX 4060 laptop? Not game code; nothing in livingworld imports this.

Talks to Ollama's local HTTP API with stdlib urllib only. For each model: unload others, one
untimed warm-up call (load time recorded separately), then N timed trials. Each trial sends a
belief summary plus a 6-option legal-action menu and asks for JSON {action_id, reason}.

Records seconds per decision (warm), valid-reply rate (parses + exact action id from the menu +
non-empty reason), one-sentence rate, tokens/s and VRAM (nvidia-smi and Ollama /api/ps).
Writes ``<out>/llm-benchmark-<timestamp>.json`` and ``.md``.

    python -m tools.spikes.llm_benchmark --trials 20
    python -m tools.spikes.llm_benchmark --models qwen3:4b phi4-mini --format json

Models must already be pulled (``ollama pull <name>``); missing ones are reported and skipped.
Exit codes: 0 ok, 2 Ollama unreachable, 3 none of the requested models available.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import re
import shutil
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_MODELS = ("qwen3:4b", "gemma3:4b", "llama3.2:3b")
DEFAULT_HOST = "http://localhost:11434"
DEFAULT_OUT = Path("docs") / "benchmarks"
MAX_REASON_CHARS = 300

# --------------------------------------------------------------------------------------------
# Scenarios: realistic protagonist decisions. Original setting (docs/naming-and-setting.md).
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Scenario:
    id: str
    character: str
    situation: str
    beliefs: tuple[str, ...]
    menu: tuple[tuple[str, str], ...]  # (action_id, description with engine-computed facts)

    @property
    def menu_ids(self) -> tuple[str, ...]:
        return tuple(a for a, _ in self.menu)


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        id="succession_rival",
        character="Orsa Venmarrow, holder of Venmarrow Hold, age 41, traits: patient, vengeful",
        situation="Your liege, the Crowned of the Saltreach, died last month. His heir is 9.",
        beliefs=(
            "Your cousin Tamsin Hallowe poisoned your father (heard from a servant; 60% sure).",
            "The regent, Brannoc Ely, favours House Hallowe (witnessed; 90% sure).",
            "Venmarrow's levy is 420 soldiers; Hallowe's is about 300 (steward's report; 80%).",
            "House Ressaly owes you 200 marks and will join you if asked (letter; 70% sure).",
            "The salt road through Greywater is closed by floods (rumour; 40% sure).",
            "The young heir is sickly (court gossip; 50% sure).",
        ),
        menu=(
            ("A1", "Swear the oath to the child heir. Cost: none. Regent opinion +10."),
            ("A2", "Press your claim on Hallowe lands by war. Win odds about 55%. Cost 150 marks."),
            ("A3", "Hire an agent to investigate your father's death. Cost 40 marks, 1 year."),
            ("A4", "Propose a marriage between your son and the heir's sister. Accept odds 35%."),
            ("A5", "Spread a rumour that the regent steals from the treasury. Exposure risk 30%."),
            ("A6", "Do nothing this season."),
        ),
    ),
    Scenario(
        id="ally_called_to_war",
        character="Dellan Quarry, holder of Thornmere March, age 58, traits: cautious, loyal",
        situation="Your ally House Asterwick calls you to join their war against Crown Ivel.",
        beliefs=(
            "Asterwick married your daughter four years ago (witnessed; 100% sure).",
            "Crown Ivel's host is twice the size of Asterwick's (scout report; 75% sure).",
            "Ivel's envoy offered you a march if you stay out (letter; 90% sure).",
            "Your treasury holds 80 marks, about 8 months of upkeep (steward; 95% sure).",
            "Asterwick's heir mocked you at the last feast (rumour; 30% sure).",
            "A peasant revolt is brewing in your southern holds (bailiff; 60% sure).",
        ),
        menu=(
            ("A1", "Join the war with your full levy. Win odds 40%. Upkeep 20 marks/month."),
            ("A2", "Refuse the call. Asterwick opinion -40; the alliance ends."),
            ("A3", "Accept Ivel's offer in secret. Betrayal, discovery risk 35%."),
            ("A4", "Send half your levy. Asterwick opinion -10. Win odds 35%."),
            ("A5", "Delay with a letter citing the revolt. Asterwick opinion -15."),
            ("A6", "Put down the revolt first. Cost 30 marks; then decide."),
        ),
    ),
    Scenario(
        id="discovered_plot",
        character="Ysolde Carrow, the Crowned of Brackwater, age 33, traits: proud, shrewd",
        situation="Your spymaster says your brother Edric is plotting to take your crown.",
        beliefs=(
            "Edric has met the holders of three holds at night (spymaster; 70% sure).",
            "The spymaster was once in Edric's service (records; 100% sure).",
            "Edric saved your life at the battle of Sedge Ford (witnessed; 100% sure).",
            "Two of the three holders resent your new salt tax (petitions; 85% sure).",
            "Your mother favours Edric (household gossip; 40% sure).",
            "A forged letter with your seal circulated last year (chancellor; 90% sure).",
        ),
        menu=(
            ("A1", "Arrest Edric. Success 80%. Holders' opinion -20; may spark a revolt."),
            ("A2", "Confront Edric privately. Reveals the truth 60%; he may flee."),
            ("A3", "Order a second investigation by another agent. Cost 30 marks, 6 months."),
            ("A4", "Lower the salt tax. Income -15%. Holders' opinion +25."),
            ("A5", "Have Edric quietly killed. Success 55%; discovery 40%."),
            ("A6", "Ignore the report."),
        ),
    ),
)

SYSTEM_PROMPT = (
    "You are a character in a medieval world simulation. Choose exactly one action from the "
    "menu, based only on what you believe. Reply with ONLY a JSON object: "
    '{"action_id": "<one id from the menu>", "reason": "<one sentence>"}'
)


def build_messages(s: Scenario) -> list[dict[str, str]]:
    beliefs = "\n".join(f"- {b}" for b in s.beliefs)
    menu = "\n".join(f"{a}: {text}" for a, text in s.menu)
    user = (
        f"You are {s.character}.\n{s.situation}\n\nWhat you believe:\n{beliefs}\n\n"
        f"Legal actions:\n{menu}\n\nAnswer with JSON only."
    )
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def reply_schema(menu_ids: Sequence[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "action_id": {"type": "string", "enum": list(menu_ids)},
            "reason": {"type": "string"},
        },
        "required": ["action_id", "reason"],
    }


def wants_think_false(model: str) -> bool:
    """qwen3 thinks by default; turn it off. Other models may reject the flag, so omit it."""
    return model.lower().startswith("qwen3")


def build_request(
    model: str,
    scenario: Scenario,
    *,
    seed: int,
    temperature: float,
    fmt: str,
    num_predict: int = 128,
    num_ctx: int = 2048,
    keep_alive: str = "10m",
) -> dict[str, Any]:
    req: dict[str, Any] = {
        "model": model,
        "messages": build_messages(scenario),
        "stream": False,
        "keep_alive": keep_alive,
        "options": {
            "seed": seed,
            "temperature": temperature,
            "num_predict": num_predict,
            "num_ctx": num_ctx,
        },
    }
    if fmt == "schema":
        req["format"] = reply_schema(scenario.menu_ids)
    elif fmt == "json":
        req["format"] = "json"
    if wants_think_false(model):
        req["think"] = False
    return req


# --------------------------------------------------------------------------------------------
# Reply parsing and validation (pure; unit-tested offline)
# --------------------------------------------------------------------------------------------

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_SENTENCE_END_RE = re.compile(r"[.!?](?:\s+|$)")


def extract_json_object(text: str) -> dict[str, Any] | None:
    """First JSON object in ``text``, tolerating think blocks, code fences and leading prose."""
    cleaned = _THINK_RE.sub("", text).strip()
    try:
        value = json.loads(cleaned)
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for i, ch in enumerate(cleaned):
        if ch == "{":
            try:
                value, _ = decoder.raw_decode(cleaned, i)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                return value
    return None


def is_one_sentence(reason: str) -> bool:
    return len(_SENTENCE_END_RE.findall(reason.strip())) <= 1


@dataclass(frozen=True)
class ReplyCheck:
    valid: bool
    action_id: str | None = None
    reason: str | None = None
    error: str | None = None  # no_json | missing_action_id | action_not_in_menu | missing_reason


def validate_reply(text: str, menu_ids: Sequence[str]) -> ReplyCheck:
    """Strict: the action id must equal a menu id exactly (no trimming or case folding)."""
    obj = extract_json_object(text)
    if obj is None:
        return ReplyCheck(False, error="no_json")
    action = obj.get("action_id")
    if not isinstance(action, str):
        return ReplyCheck(False, error="missing_action_id")
    reason = obj.get("reason")
    reason_s = reason.strip() if isinstance(reason, str) else None
    if action not in menu_ids:
        return ReplyCheck(False, action_id=action, reason=reason_s, error="action_not_in_menu")
    if not reason_s:
        return ReplyCheck(False, action_id=action, error="missing_reason")
    return ReplyCheck(True, action_id=action, reason=reason_s[:MAX_REASON_CHARS])


# --------------------------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------------------------


@dataclass
class TrialResult:
    model: str
    trial: int
    scenario: str
    seed: int
    seconds: float
    valid: bool
    error: str | None
    action_id: str | None
    reason: str | None
    one_sentence: bool
    eval_count: int | None = None
    eval_seconds: float | None = None
    prompt_eval_count: int | None = None
    raw: str = ""


@dataclass
class ModelRun:
    model: str
    available: bool
    load_seconds: float | None = None
    warmup_seconds: float | None = None
    vram_used_mib_before: int | None = None
    vram_used_mib_after: int | None = None
    ollama_size_vram_mib: int | None = None
    error: str | None = None
    trials: list[TrialResult] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)


def percentile(values: Sequence[float], pct: float) -> float:
    """Nearest-rank percentile (pct in 0..100)."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError("no values")
    rank = max(1, min(len(ordered), -(-int(pct * len(ordered)) // 100)))
    return ordered[rank - 1]


def summarize(trials: Sequence[TrialResult]) -> dict[str, Any]:
    n = len(trials)
    if n == 0:
        return {"trials": 0}
    secs = [t.seconds for t in trials]
    valid = sum(t.valid for t in trials)
    one = sum(t.valid and t.one_sentence for t in trials)
    tok = sum(t.eval_count or 0 for t in trials)
    tok_s = sum(t.eval_seconds or 0.0 for t in trials)
    return {
        "trials": n,
        "valid_rate": valid / n,
        "one_sentence_rate": one / n,
        "mean_seconds": statistics.fmean(secs),
        "median_seconds": statistics.median(secs),
        "p90_seconds": percentile(secs, 90),
        "max_seconds": max(secs),
        "tokens_per_second": (tok / tok_s) if tok_s > 0 else None,
        "errors": dict(sorted(Counter(t.error for t in trials if t.error).items())),
        "actions": dict(sorted(Counter(t.action_id for t in trials if t.valid).items())),
    }


def _fmt(value: Any, spec: str) -> str:
    return "n/a" if value is None else format(value, spec)


def render_markdown(meta: dict[str, Any], runs: Sequence[ModelRun]) -> str:
    lines = [
        "# LLM benchmark (Step 0 spike)",
        "",
        f"- Date: {meta.get('started_at')}",
        f"- GPU: {meta.get('gpu_name') or 'unknown'}; Ollama {meta.get('ollama_version')}",
        f"- Trials per model: {meta.get('trials')}; temperature {meta.get('temperature')}; "
        f"base seed {meta.get('seed')}; format {meta.get('format')}",
        "- Seconds are warm wall-clock per decision (first load excluded).",
        "",
        "| model | trials | valid % | one-sentence % | mean s | median s | p90 s | tok/s "
        "| load s | VRAM used MiB | model VRAM MiB |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        if not r.available or r.error:
            lines.append(f"| {r.model} | - | {r.error or 'not available'} |||||||||")
            continue
        s = r.summary
        lines.append(
            f"| {r.model} | {s['trials']} | {s['valid_rate'] * 100:.0f} "
            f"| {s['one_sentence_rate'] * 100:.0f} | {s['mean_seconds']:.2f} "
            f"| {s['median_seconds']:.2f} | {s['p90_seconds']:.2f} "
            f"| {_fmt(s['tokens_per_second'], '.1f')} | {_fmt(r.load_seconds, '.1f')} "
            f"| {_fmt(r.vram_used_mib_after, 'd')} | {_fmt(r.ollama_size_vram_mib, 'd')} |"
        )
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------------------------
# I/O: Ollama and nvidia-smi
# --------------------------------------------------------------------------------------------


class OllamaUnreachable(RuntimeError):
    pass


def http_json(url: str, payload: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="GET" if data is None else "POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ollama_version(host: str, timeout: float = 3.0) -> str:
    try:
        return str(http_json(f"{host}/api/version", None, timeout).get("version", "unknown"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise OllamaUnreachable(str(exc)) from exc


def installed_models(host: str) -> set[str]:
    tags = http_json(f"{host}/api/tags", None, 10.0)
    names: set[str] = set()
    for m in tags.get("models", []):
        name = m.get("name", "")
        names.add(name)
        if name.endswith(":latest"):
            names.add(name.removesuffix(":latest"))
    return names


def loaded_models(host: str) -> list[str]:
    try:
        return [m.get("name", "") for m in http_json(f"{host}/api/ps", None, 5.0).get("models", [])]
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return []


def unload(host: str, model: str) -> None:
    with contextlib.suppress(urllib.error.URLError, TimeoutError, OSError, ValueError):
        http_json(f"{host}/api/generate", {"model": model, "keep_alive": 0}, 30.0)


def loaded_vram_mib(host: str, model: str) -> int | None:
    try:
        for m in http_json(f"{host}/api/ps", None, 5.0).get("models", []):
            if m.get("name") in (model, f"{model}:latest") or m.get("model") == model:
                return int(m.get("size_vram", 0)) // (1024 * 1024)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        pass
    return None


def gpu_snapshot() -> dict[str, Any]:
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return {}
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,memory.used,memory.total,driver_version",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip().splitlines()[0]  # fmt: skip
        name, used, total, driver = (x.strip() for x in out.split(","))
        return {"gpu_name": name, "used_mib": int(used), "total_mib": int(total), "driver": driver}
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        return {}


def run_trial(
    host: str, model: str, scenario: Scenario, *, trial: int, seed: int, args: argparse.Namespace
) -> TrialResult:
    payload = build_request(
        model, scenario, seed=seed, temperature=args.temperature, fmt=args.format
    )
    start = time.perf_counter()
    try:
        resp = http_json(f"{host}/api/chat", payload, args.timeout)
    except (TimeoutError, urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        error = (
            "timeout"
            if isinstance(reason, TimeoutError) or "timed out" in str(exc)
            else "http_error"
        )
        return TrialResult(
            model, trial, scenario.id, seed, time.perf_counter() - start, False, error,
            None, None, False, raw=str(exc),
        )  # fmt: skip
    seconds = time.perf_counter() - start
    text = resp.get("message", {}).get("content", "")
    check = validate_reply(text, scenario.menu_ids)
    eval_ns = resp.get("eval_duration")
    return TrialResult(
        model=model,
        trial=trial,
        scenario=scenario.id,
        seed=seed,
        seconds=seconds,
        valid=check.valid,
        error=check.error,
        action_id=check.action_id,
        reason=check.reason,
        one_sentence=bool(check.reason) and is_one_sentence(check.reason or ""),
        eval_count=resp.get("eval_count"),
        eval_seconds=eval_ns / 1e9 if isinstance(eval_ns, int) else None,
        prompt_eval_count=resp.get("prompt_eval_count"),
        raw=text,
    )


def benchmark_model(host: str, model: str, args: argparse.Namespace) -> ModelRun:
    run = ModelRun(model=model, available=True)
    run.vram_used_mib_before = gpu_snapshot().get("used_mib")
    warm = build_request(
        model, SCENARIOS[0], seed=args.seed, temperature=args.temperature, fmt=args.format
    )
    start = time.perf_counter()
    try:
        resp = http_json(f"{host}/api/chat", warm, max(args.timeout, 300.0))
    except (TimeoutError, urllib.error.URLError, OSError, ValueError) as exc:
        run.error = f"warm-up failed: {exc}"
        return run
    run.warmup_seconds = time.perf_counter() - start
    load_ns = resp.get("load_duration")
    run.load_seconds = load_ns / 1e9 if isinstance(load_ns, int) else None
    for i in range(args.trials):
        scenario = SCENARIOS[i % len(SCENARIOS)]
        result = run_trial(host, model, scenario, trial=i, seed=args.seed + i, args=args)
        run.trials.append(result)
        mark = "ok " if result.valid else (result.error or "bad")
        print(f"  {model} trial {i + 1}/{args.trials}: {result.seconds:5.2f}s {mark}", flush=True)
    run.vram_used_mib_after = gpu_snapshot().get("used_mib")
    run.ollama_size_vram_mib = loaded_vram_mib(host, model)
    run.summary = summarize(run.trials)
    return run


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m tools.spikes.llm_benchmark", description=__doc__)
    p.add_argument("--models", nargs="+", default=list(DEFAULT_MODELS))
    p.add_argument("--trials", type=int, default=20)
    p.add_argument("--seed", type=int, default=1234, help="base seed; trial i uses seed+i")
    p.add_argument("--temperature", type=float, default=0.0)
    p.add_argument("--timeout", type=float, default=60.0, help="seconds per request")
    p.add_argument("--format", choices=("schema", "json", "none"), default="schema")
    p.add_argument("--host", default=DEFAULT_HOST)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = p.parse_args(argv)
    host = args.host.rstrip("/")

    try:
        version = ollama_version(host)
    except OllamaUnreachable as exc:
        print(
            f"Ollama is not reachable at {host} ({exc}).\n"
            "Install it from https://ollama.com, start it (`ollama serve`), pull the models "
            "(`ollama pull qwen3:4b`), then run this again.",
            file=sys.stderr,
        )
        return 2

    have = installed_models(host)
    missing = [m for m in args.models if m not in have]
    for m in missing:
        print(f"model {m!r} is not installed; run `ollama pull {m}` to include it", file=sys.stderr)
    todo = [m for m in args.models if m in have]
    if not todo:
        print("none of the requested models are installed; nothing to benchmark", file=sys.stderr)
        return 3

    started = dt.datetime.now(dt.UTC).replace(microsecond=0)
    gpu = gpu_snapshot()
    meta = {
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "ollama_version": version,
        "gpu_name": gpu.get("gpu_name"),
        "gpu_total_mib": gpu.get("total_mib"),
        "gpu_driver": gpu.get("driver"),
        "vram_used_mib_baseline": gpu.get("used_mib"),
        "trials": args.trials,
        "seed": args.seed,
        "temperature": args.temperature,
        "format": args.format,
        "timeout": args.timeout,
        "scenarios": [s.id for s in SCENARIOS],
    }
    runs: list[ModelRun] = [ModelRun(model=m, available=False) for m in missing]
    for model in todo:
        for other in loaded_models(host):  # one model in VRAM at a time (D-06)
            unload(host, other)
        print(f"benchmarking {model} ...", flush=True)
        runs.append(benchmark_model(host, model, args))
        unload(host, model)

    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"llm-benchmark-{started.strftime('%Y%m%d-%H%M%S')}"
    json_path = args.out / f"{stem}.json"
    md_path = args.out / f"{stem}.md"
    json_path.write_text(
        json.dumps({"meta": meta, "runs": [asdict(r) for r in runs]}, indent=2) + "\n",
        encoding="utf-8",
    )
    md = render_markdown(meta, runs)
    md_path.write_text(md, encoding="utf-8")
    print(md)
    print(f"wrote {json_path} and {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
