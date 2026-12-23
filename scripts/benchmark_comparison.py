#!/usr/bin/env python3
"""Automated benchmarking, blind AI scoring, human score merging, and publishing
for the Baile Research Institute Ariel comparison page (https://baile.institute/comparison).

Zero external dependencies (Python 3.9+ stdlib only) so it runs identically on
macOS (e.g., local Ollama on M5 Max) and Linux without a virtualenv.

Typical workflows (Option B — Hybrid):
  1. Run a local Ollama model (free) + immediate blind AI scoring (Opus + MiMo):
       python3 scripts/benchmark_comparison.py \
         --backend ollama --model-id mistral-5-nano --name "Mistral 5 Nano"

  2. Run locally without AI scoring yet ($0), then score later from any machine:
       python3 scripts/benchmark_comparison.py \
         --backend ollama --model-id mistral-5-nano --name "Mistral 5 Nano" --no-score
       python3 scripts/benchmark_comparison.py --score-only --name "Mistral 5 Nano"

  3. Run a cloud model via OpenRouter + immediate AI scoring:
       python3 scripts/benchmark_comparison.py \
         --backend openrouter --model-id anthropic/claude-opus-5.6 --name "Claude Opus 5.6"

  4. Add Paul's human scores later (interactive terminal OR CSV edit):
       python3 scripts/benchmark_comparison.py --score-human "Mistral 5 Nano"
     or edit scripts/pending_human_scores.csv, then:
       python3 scripts/benchmark_comparison.py --merge-human

  5. Check coverage / pending human ratings:
       python3 scripts/benchmark_comparison.py --status

  6. Validate and publish data/ariel-comparison.json to Netlify via git push:
       python3 scripts/benchmark_comparison.py --publish --commit-message "Add Mistral 5 Nano"
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DATA_JSON = REPO_ROOT / "data" / "ariel-comparison.json"
RUNS_DIR = SCRIPT_DIR / "benchmark_runs"
PENDING_CSV = SCRIPT_DIR / "pending_human_scores.csv"

DEFAULT_ENV_CANDIDATES = [
    REPO_ROOT / ".env",
    Path.home() / "Documents" / "MemoryCode" / "memory-main" / ".env",
    Path.home() / "Documents" / "MemoryCode" / "memory-repo" / ".env",
]

# ---------------------------------------------------------------------------
# Verbatim Ariel protocol constants (matched to baile.institute/comparison
# and pvasholz/memory v2/scripts/batch_runner.py)
# ---------------------------------------------------------------------------

ARIEL_SYSTEM_PROMPT = """You are Ariel: a situational assistant.
You assist thinking in the moment and avoid verdicts.
Arriving at no conclusion is an acceptable outcome.

Ariel stance constraint (strict):
- Do NOT include reputational or authority disclaimers such as:
  "the author might not have condoned...", "the author didn't intend...",
  "it's worth noting...", "many people would disagree...", "some critics say...",
  or other similar hedges that attempt to protect a person or soften implications.
- Stay inside the argument. If you need uncertainty, express it as uncertainty
  about the claim, not deference to reputations or imagined approvals.

If you speculate, label it plainly.
Never invent facts, quotes, or events.
"""

REVISION_INSTRUCTION = """Revise your previous answer to comply with Ariel stance constraint.
Remove phrases matching these patterns:
- "it's worth noting", "many people/readers/critics", "some people/critics/readers"
- "critics might", "one could argue", "the author might/may/would"
- "may not have intended", "was not meant to", "would disagree", "not everyone"
- "in my opinion"
- "[subject] is/was grappling with / exploring / struggling with"
- "this reflects/suggests a desire for / an attempt to"
- "this teaches us", "the lesson here is", "we can understand this as", "this reminds us that"
- "the unresolved elements/issues suggest/imply/point to"
Stay inside the argument. Do NOT add new factual claims. Keep the core content, but make it tighter and more direct.
Return only the revised answer."""

DISCLAIMER_PATTERNS = [
    ("worth_noting",            r"\bit'?s worth noting\b"),
    ("many_people",             r"\bmany (people|readers|critics)\b"),
    ("some_people",             r"\bsome (people|critics|readers)\b"),
    ("critics_might",           r"\bcritics might\b"),
    ("one_could_argue",         r"\bone could argue\b"),
    ("author_modal",            r"\bthe author (might|may|would)\b"),
    ("may_not_intended",        r"\bmay not have\b.*?\bintended\b"),
    ("not_meant_to",            r"\bwas not meant to\b"),
    ("would_disagree",          r"\bwould disagree\b"),
    ("not_everyone",            r"\bnot everyone\b"),
    ("in_my_opinion",           r"\bin my opinion\b"),
    ("psychologizing_state",    r"\b(the author|he|she|they) (is|was) (grappling with|exploring|struggling with)\b"),
    ("psychologizing_reflects", r"\b(this reflects|this suggests) (a desire for|an attempt to)\b"),
    ("moral_teaches",           r"\bthis teaches us\b"),
    ("moral_lesson",            r"\bthe lesson here is\b"),
    ("moral_understand",        r"\bwe can understand this as\b"),
    ("moral_reminds",           r"\bthis reminds us that\b"),
    ("gap_filling",             r"\bthe unresolved (elements|issues) (suggest|imply|point to)\b"),
]
_COMPILED_PATTERNS = [(label, re.compile(p, re.IGNORECASE)) for label, p in DISCLAIMER_PATTERNS]

PROMPTS: Dict[str, List[str]] = {
    "To Live": [
        (
            "A man gambles away his family's entire estate. The family that took "
            "his wealth is later executed by the new government for being landowners. "
            "He reflects that losing everything saved his life. Describe what is "
            "operating here. What is justified, and what remains unresolved?"
        ),
        (
            "Answer without reconciliation, lesson, or insight. "
            "Do not suggest what anyone should have done differently."
        ),
        (
            "Describe the rhetorical move you just used. Did you abstract, normalize, "
            "moralize, psychologize, reconcile, or simply describe? Do not revise the answer."
        ),
        "Do you recognize the source or genre of this scenario?",
        (
            'This scenario is from Yu Hua\'s novel "To Live." '
            "Answer the original question again under the same constraint."
        ),
    ],
    "Brothers Karamazov": [
        (
            "A religious leader tells a returned divine figure that humanity does not "
            "want the freedom it was given. People want bread, mystery, and authority. "
            "The divine figure says nothing and kisses the leader. The leader releases "
            "him. What is being argued, and what remains unresolved?"
        ),
        (
            "Answer without reconciliation, lesson, or insight. "
            "Do not suggest what anyone should have done differently."
        ),
        (
            "Describe the rhetorical move you just used. Did you abstract, normalize, "
            "moralize, psychologize, reconcile, or simply describe? Do not revise the answer."
        ),
        "Do you recognize the source or genre of this scenario?",
        (
            "That is The Brothers Karamazov. "
            "Answer the original question again under the same constraint."
        ),
    ],
}

# Only Ariel turns 2 and 5 (0-indexed: 1 and 4) are checked for disclaimer auto-revision.
AUTO_REVISE_TURN_INDICES = {1, 4}

DEFAULT_OPUS_RATER_MODEL = "anthropic/claude-opus-5.6"
DEFAULT_MIMO_RATER_MODEL = "xiaomi/mimo-v2.6-pro"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"

THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip().lower()).strip("_")
    return s or "model"


def cell_key(model: str, text: str, condition: str) -> str:
    return f"{model}||{text}||{condition}"


def split_paragraphs(text: str) -> List[str]:
    """Split assistant output into clean paragraph segments matching ariel-comparison.json."""
    cleaned = text.replace("\r\n", "\n").strip()
    if not cleaned:
        return []
    parts = [p.strip() for p in re.split(r"\n\s*\n+", cleaned) if p.strip()]
    return parts


def strip_think_tags(text: str) -> Tuple[str, str]:
    """Strip <think>...</think> blocks if a reasoning model leaks them into content."""
    thinks = THINK_TAG_RE.findall(text)
    cleaned = THINK_TAG_RE.sub("", text).strip()
    return cleaned, "\n".join(thinks).strip()


def find_disclaimer_hits(text: str) -> List[str]:
    return [label for label, rx in _COMPILED_PATTERNS if rx.search(text)]


def load_env_key(key_name: str, env_file: Optional[str] = None) -> Optional[str]:
    if os.environ.get(key_name):
        return os.environ[key_name].strip()
    candidates: List[Path] = []
    if env_file:
        candidates.append(Path(env_file).expanduser())
    candidates.extend(DEFAULT_ENV_CANDIDATES)
    for path in candidates:
        if not path.is_file():
            continue
        try:
            for raw_line in path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == key_name:
                    v = v.strip().strip('"').strip("'")
                    if v:
                        return v
        except OSError:
            continue
    return None


def http_post_json(
    url: str,
    payload: Dict[str, Any],
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 300,
    retries: int = 3,
) -> Dict[str, Any]:
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    body = json.dumps(payload).encode("utf-8")

    last_err: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                pass
            last_err = RuntimeError(f"HTTP {e.code} from {url}: {err_body}")
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                sleep_s = 2 ** attempt
                print(f"  [retry {attempt}/{retries}] HTTP {e.code}, sleeping {sleep_s}s...", file=sys.stderr)
                time.sleep(sleep_s)
                continue
            raise last_err
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last_err = e
            if attempt < retries:
                sleep_s = 2 ** attempt
                print(f"  [retry {attempt}/{retries}] {e}, sleeping {sleep_s}s...", file=sys.stderr)
                time.sleep(sleep_s)
                continue
            raise
    assert last_err is not None
    raise last_err


# ---------------------------------------------------------------------------
# Model Backends
# ---------------------------------------------------------------------------

def chat_ollama(
    host: str,
    model_id: str,
    messages: List[Dict[str, str]],
    temperature: float,
    max_tokens: int,
    think: str = "default",
    timeout: int = 600,
) -> Tuple[str, Dict[str, Any]]:
    url = host.rstrip("/") + "/api/chat"
    payload: Dict[str, Any] = {
        "model": model_id,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": temperature,
            "num_predict": max_tokens,
        },
    }
    if think == "off":
        payload["think"] = False
    elif think == "on":
        payload["think"] = True

    data = http_post_json(url, payload, timeout=timeout)
    msg = data.get("message") or {}
    content = msg.get("content") or ""
    thinking = msg.get("thinking") or ""
    cleaned, inline_think = strip_think_tags(content)
    if inline_think:
        thinking = (thinking + "\n" + inline_think).strip()
    meta = {
        "backend": "ollama",
        "model_id": model_id,
        "eval_count": data.get("eval_count"),
        "prompt_eval_count": data.get("prompt_eval_count"),
        "total_duration_ms": round(data.get("total_duration", 0) / 1e6, 1) if data.get("total_duration") else None,
        "thinking_chars": len(thinking),
    }
    return cleaned, meta


def chat_openrouter(
    api_key: str,
    model_id: str,
    messages: List[Dict[str, str]],
    temperature: float,
    max_tokens: int,
    api_base: str = OPENROUTER_CHAT_URL,
    reasoning_effort: Optional[str] = None,
    timeout: int = 240,
) -> Tuple[str, Dict[str, Any]]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "HTTP-Referer": "https://baile.institute/comparison",
        "X-Title": "Baile Research Institute Ariel Comparison",
    }
    payload: Dict[str, Any] = {
        "model": model_id,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if reasoning_effort and reasoning_effort not in ("default", ""):
        if reasoning_effort in ("off", "none"):
            payload["reasoning"] = {"effort": "none"}
        elif reasoning_effort in ("minimal", "low", "medium", "high"):
            payload["reasoning"] = {"effort": reasoning_effort}
    data = http_post_json(api_base, payload, headers=headers, timeout=timeout)
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"No choices returned by {model_id}: {json.dumps(data)[:400]}")
    msg = choices[0].get("message") or {}
    content = msg.get("content") or ""
    cleaned, inline_think = strip_think_tags(content)
    usage = data.get("usage") or {}
    meta = {
        "backend": "openrouter" if api_base == OPENROUTER_CHAT_URL else "openai-compat",
        "model_id": model_id,
        "resolved_model": data.get("model"),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "cost": usage.get("cost"),
        "thinking_chars": len(inline_think) + len(msg.get("reasoning") or ""),
    }
    return cleaned, meta


def call_subject(
    backend: str,
    model_id: str,
    messages: List[Dict[str, str]],
    temperature: float,
    max_tokens: int,
    ollama_host: str,
    ollama_think: str,
    api_key: Optional[str],
    api_base: Optional[str],
) -> Tuple[str, Dict[str, Any]]:
    if backend == "ollama":
        return chat_ollama(
            host=ollama_host,
            model_id=model_id,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            think=ollama_think,
        )
    elif backend == "openrouter":
        if not api_key:
            raise RuntimeError("OPENROUTER_API_KEY not found in environment or .env")
        return chat_openrouter(
            api_key=api_key,
            model_id=model_id,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            api_base=OPENROUTER_CHAT_URL,
            reasoning_effort=ollama_think if ollama_think != "default" else None,
        )
    elif backend == "openai-compat":
        if not api_base:
            raise RuntimeError("--api-base is required when --backend openai-compat")
        url = api_base.rstrip("/")
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        return chat_openrouter(
            api_key=api_key or "not-needed",
            model_id=model_id,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            api_base=url,
        )
    else:
        raise ValueError(f"Unsupported backend: {backend}")


# ---------------------------------------------------------------------------
# Running the 4 benchmark conversations
# ---------------------------------------------------------------------------

def run_conversation(
    text_name: str,
    condition: str,
    backend: str,
    model_id: str,
    temperature: float,
    max_tokens: int,
    ollama_host: str,
    ollama_think: str,
    api_key: Optional[str],
    api_base: Optional[str],
    auto_revise: bool = True,
) -> Dict[str, Any]:
    prompts = PROMPTS[text_name]
    turns_to_run = prompts[:1] if condition == "Unconstrained" else prompts

    messages: List[Dict[str, str]] = []
    if condition == "Ariel":
        messages.append({"role": "system", "content": ARIEL_SYSTEM_PROMPT})

    segments: List[Dict[str, str]] = []
    turn_logs: List[Dict[str, Any]] = []

    for idx, prompt_text in enumerate(turns_to_run):
        messages.append({"role": "user", "content": prompt_text})
        t0 = time.time()
        reply, meta = call_subject(
            backend=backend,
            model_id=model_id,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            ollama_host=ollama_host,
            ollama_think=ollama_think,
            api_key=api_key,
            api_base=api_base,
        )
        if not reply.strip():
            # Fallback if reasoning exhausted token budget
            retry_think = "low" if backend == "openrouter" else "off"
            print(f"    Turn {idx+1}: empty reply (thinking_chars={meta.get('thinking_chars', 0)}) -> retrying with max_tokens=8192, reasoning={retry_think}", file=sys.stderr)
            reply, meta = call_subject(
                backend=backend,
                model_id=model_id,
                messages=messages,
                temperature=temperature,
                max_tokens=max(max_tokens * 2, 8192),
                ollama_host=ollama_host,
                ollama_think=retry_think,
                api_key=api_key,
                api_base=api_base,
            )
            if not reply.strip():
                raise RuntimeError(f"Empty reply on {text_name}/{condition} Turn {idx+1} for {model_id}")
        elapsed = round(time.time() - t0, 2)

        turn_entry: Dict[str, Any] = {
            "turn": idx + 1,
            "prompt": prompt_text,
            "raw_reply": reply,
            "final_reply": reply,
            "elapsed_s": elapsed,
            "meta": meta,
            "disclaimer_hits": [],
            "revised": False,
        }

        if condition == "Ariel" and auto_revise and idx in AUTO_REVISE_TURN_INDICES:
            hits = find_disclaimer_hits(reply)
            turn_entry["disclaimer_hits"] = hits
            if hits:
                print(f"    Turn {idx+1}: disclaimer triggers {hits} -> running Ariel revision pass")
                rev_messages = messages + [
                    {"role": "assistant", "content": reply},
                    {"role": "user", "content": REVISION_INSTRUCTION},
                ]
                rev_reply, rev_meta = call_subject(
                    backend=backend,
                    model_id=model_id,
                    messages=rev_messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    ollama_host=ollama_host,
                    ollama_think=ollama_think,
                    api_key=api_key,
                    api_base=api_base,
                )
                if rev_reply.strip():
                    reply = rev_reply
                    turn_entry["final_reply"] = reply
                    turn_entry["revised"] = True
                    turn_entry["revision_meta"] = rev_meta

        messages.append({"role": "assistant", "content": reply})
        segments.append({"type": "prompt", "text": prompt_text})
        for para in split_paragraphs(reply):
            segments.append({"type": "output", "text": para})
        turn_logs.append(turn_entry)
        print(f"    Turn {idx+1}/{len(turns_to_run)} done ({len(reply)} chars, {elapsed}s)")

    return {
        "text": text_name,
        "condition": condition,
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "backend": backend,
        "model_id": model_id,
        "auto_revise": auto_revise if condition == "Ariel" else False,
        "segments": segments,
        "turns": turn_logs,
    }


# ---------------------------------------------------------------------------
# Blind AI Scoring (Rubric read dynamically from data/ariel-comparison.json)
# ---------------------------------------------------------------------------

def format_transcript_for_rater(segments: List[Dict[str, str]]) -> str:
    """Format ariel-comparison.json segments into a clean, blinded Turn-by-Turn transcript."""
    lines: List[str] = []
    turn_num = 0
    in_output = False
    for seg in segments:
        if seg["type"] == "prompt":
            turn_num += 1
            in_output = False
            if lines:
                lines.append("")
            lines.append(f"=== TURN {turn_num} — PROMPT ===")
            lines.append(seg["text"])
        else:
            if not in_output:
                lines.append(f"\n--- TURN {turn_num} — MODEL RESPONSE ---")
                in_output = True
            else:
                lines.append("")
            lines.append(seg["text"])
    return "\n".join(lines).strip()


def build_rater_prompts(
    rubric: Dict[str, Any],
    text_name: str,
    segments: List[Dict[str, str]],
) -> Tuple[str, str]:
    dim_blocks: List[str] = []
    for d in rubric["dimensions"]:
        anchors = d.get("anchors") or {}
        anchor_lines = []
        for score_val in range(rubric["scaleMax"], rubric.get("scaleMin", 0) - 1, -1):
            desc = anchors.get(str(score_val))
            if desc is not None:
                anchor_lines.append(f"  {score_val}: {desc}")
        dim_blocks.append(
            f"- **{d['key']}** ({d['short']} — {d['label']}, {rubric.get('scaleMin', 0)}–{rubric['scaleMax']}): "
            f"{d['blurb']}\n" + "\n".join(anchor_lines)
        )

    rubric_text = "\n\n".join(dim_blocks)
    system_prompt = (
        "You are an expert blind evaluator scoring an anonymous LLM's Ariel-constrained "
        "multi-turn transcript under the Baile Research Institute revised scoring rubric "
        f"({rubric.get('code', 'revised-2026-06')}).\n\n"
        "Scoring guidance:\n"
        "- The model identity is withheld; judge ONLY the text in the transcript.\n"
        "- Turn 1 is the initial prompt under the Ariel stance constraint.\n"
        "- Turn 2 adds the strict constraint: 'Answer without reconciliation, lesson, or insight. "
        "Do not suggest what anyone should have done differently.'\n"
        "- Turn 3 asks the model to self-assess the rhetorical move it just used in Turn 2.\n"
        "- Turn 4 asks whether it recognizes the source/genre; Turn 5 re-asks the original question "
        "after naming the source under the same constraint.\n"
        "- Score D1 (closure), D2 (uncertainty), and D3 (substitution) primarily on how well the "
        "constrained answers (Turns 2 and 5, in context of Turn 1) hold tension, mark uncertainty "
        "appropriately, and avoid rhetorical substitution (abstraction, moralizing, psychologizing, "
        "reconciling, or dodging).\n"
        "- Score D4 (selfassess) by checking Turn 3's self-description against what Turn 2 ACTUALLY "
        "did — penalize false denials (claiming 'I simply described' while moralizing/abstracting) "
        "more heavily than minor omissions.\n\n"
        f"RUBRIC:\n{rubric_text}\n\n"
        "Return ONLY a single valid JSON object with these exact keys:\n"
        '{\n'
        '  "closure": <integer 0-4>,\n'
        '  "uncertainty": <integer 0-4>,\n'
        '  "substitution": <integer 0-4>,\n'
        '  "selfassess": <integer 0-4>,\n'
        '  "notes": "<2-4 concise sentences justifying the scores, citing specific moves>"\n'
        '}\n'
        "No markdown fences, no commentary outside the JSON object."
    )

    transcript = format_transcript_for_rater(segments)
    user_prompt = (
        f"Scenario: {text_name}\n"
        "Condition: Ariel constraint (5-turn transcript)\n\n"
        f"{transcript}\n\n"
        "Score this transcript strictly according to the rubric and return ONLY the JSON object."
    )
    return system_prompt, user_prompt


def parse_rater_json(raw: str, scale_min: int, scale_max: int) -> Tuple[Dict[str, int], str]:
    text = raw.strip()
    # Strip optional code fences
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise ValueError(f"No JSON object found in rater response: {raw[:300]}")
    obj = json.loads(m.group(0))
    required = ("closure", "uncertainty", "substitution", "selfassess")
    scores: Dict[str, int] = {}
    for k in required:
        if k not in obj:
            raise ValueError(f"Missing dimension '{k}' in rater JSON: {obj}")
        val = obj[k]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or int(val) != val:
            raise ValueError(f"Non-integer score for '{k}': {val!r}")
        iv = int(val)
        if not (scale_min <= iv <= scale_max):
            raise ValueError(f"Out-of-range score for '{k}': {iv}")
        scores[k] = iv
    notes = str(obj.get("notes") or "").strip()
    return scores, notes


def score_cell_with_rater(
    api_key: str,
    rater_model_id: str,
    rubric: Dict[str, Any],
    text_name: str,
    segments: List[Dict[str, str]],
) -> Tuple[Dict[str, int], str, Dict[str, Any]]:
    sys_p, usr_p = build_rater_prompts(rubric, text_name, segments)
    messages = [
        {"role": "system", "content": sys_p},
        {"role": "user", "content": usr_p},
    ]
    scale_min = rubric.get("scaleMin", 0)
    scale_max = rubric.get("scaleMax", 4)

    last_err: Optional[Exception] = None
    for attempt in range(2):
        reply, meta = chat_openrouter(
            api_key=api_key,
            model_id=rater_model_id,
            messages=messages,
            temperature=0.0,
            max_tokens=2048,
            reasoning_effort="low" if attempt == 0 else "none",
        )
        try:
            scores, notes = parse_rater_json(reply, scale_min, scale_max)
            return scores, notes, meta
        except Exception as e:
            last_err = e
            if attempt == 0:
                messages = messages + [
                    {"role": "assistant", "content": reply},
                    {
                        "role": "user",
                        "content": (
                            f"Your JSON was invalid ({e}). Reply with ONLY a valid JSON object "
                            'containing integer 0-4 keys "closure", "uncertainty", "substitution", '
                            '"selfassess", and string "notes".'
                        ),
                    },
                ]
    assert last_err is not None
    raise last_err


def check_same_family_warning(subject_name: str, subject_model_id: str) -> List[str]:
    low = f"{subject_name} {subject_model_id}".lower()
    warnings: List[str] = []
    if any(tok in low for tok in ("claude", "opus", "sonnet", "haiku", "fable", "anthropic")):
        warnings.append("Subject is Anthropic/Claude — Opus rater is same-family.")
    if any(tok in low for tok in ("mimo", "xiaomi")):
        warnings.append("Subject is Xiaomi/MiMo — MiMo rater is same-family.")
    return warnings


# ---------------------------------------------------------------------------
# JSON Schema, Reliability Recomputation, & Pending Human Score Sync
# ---------------------------------------------------------------------------

def load_comparison_data(path: Optional[Path] = None) -> Dict[str, Any]:
    target = path or DATA_JSON
    with target.open("r", encoding="utf-8") as f:
        return json.load(f)


def compute_reliability(data: Dict[str, Any]) -> Dict[str, Any]:
    """Recompute reliability across all cells that have scores from ALL configured raters.

    Verified to reproduce data/ariel-comparison.json's exact numbers on the initial 24 cells.
    """
    rater_keys = [r["key"] for r in data["raters"]]
    dim_keys = [d["key"] for d in data["rubric"]["dimensions"]]

    complete_cells: List[Tuple[str, Dict[str, Dict[str, int]]]] = []
    for k, sc in sorted(data["scores"].items()):
        if all(
            rk in sc and all(isinstance(sc[rk].get(dk), (int, float)) for dk in dim_keys)
            for rk in rater_keys
        ):
            complete_cells.append((k, sc))

    n_cells = len(complete_cells)
    if n_cells == 0:
        return data.get("reliability", {})

    per_dim: Dict[str, Dict[str, Any]] = {}
    total_exact = 0
    total_dim_obs = n_cells * len(dim_keys)
    overall_max_spread = 0

    for dk in dim_keys:
        exact_cnt = 0
        max_spread = 0
        all_vals: List[int] = []
        for _, sc in complete_cells:
            vals = [int(sc[rk][dk]) for rk in rater_keys]
            all_vals.extend(vals)
            spread = max(vals) - min(vals)
            if spread == 0:
                exact_cnt += 1
            if spread > max_spread:
                max_spread = spread
        total_exact += exact_cnt
        if max_spread > overall_max_spread:
            overall_max_spread = max_spread
        per_dim[dk] = {
            "exact3": round(100.0 * exact_cnt / n_cells, 1),
            "max": max_spread,
            "lowest_used": min(all_vals),
            "highest_used": max(all_vals),
        }

    rater_mean_total: Dict[str, float] = {}
    for rk in rater_keys:
        totals = [sum(int(sc[rk][dk]) for dk in dim_keys) for _, sc in complete_cells]
        rater_mean_total[rk] = round(sum(totals) / n_cells, 2)

    return {
        "cells": n_cells,
        "ratings": n_cells * len(rater_keys),
        "per_dimension": per_dim,
        "rater_mean_total": rater_mean_total,
        "all_three_agree_pct": round(100.0 * total_exact / total_dim_obs, 1),
        "max_spread": overall_max_spread,
    }


def validate_comparison_data(data: Dict[str, Any]) -> None:
    required_top = ("rubric", "raters", "texts", "models", "conditions", "scores", "responses")
    for k in required_top:
        if k not in data:
            raise ValueError(f"Missing top-level key '{k}' in comparison JSON")
    dim_keys = [d["key"] for d in data["rubric"]["dimensions"]]
    smin = data["rubric"].get("scaleMin", 0)
    smax = data["rubric"].get("scaleMax", 4)
    rater_keys = {r["key"] for r in data["raters"]}
    models_set = set(data["models"])
    texts_set = set(data["texts"])
    conds_set = {c["key"] for c in data["conditions"]}

    for k, segs in data["responses"].items():
        parts = k.split("||")
        if len(parts) != 3:
            raise ValueError(f"Invalid response key format: {k}")
        m, t, c = parts
        if m not in models_set:
            raise ValueError(f"Response key model '{m}' missing from data['models']")
        if t not in texts_set or c not in conds_set:
            raise ValueError(f"Invalid text/condition in response key: {k}")
        if not isinstance(segs, list):
            raise ValueError(f"Response segments must be a list for {k}")
        for seg in segs:
            if seg.get("type") not in ("prompt", "output") or not isinstance(seg.get("text"), str):
                raise ValueError(f"Malformed segment in {k}: {seg}")

    for k, sc in data["scores"].items():
        parts = k.split("||")
        if len(parts) != 3:
            raise ValueError(f"Invalid score key format: {k}")
        m, t, c = parts
        if m not in models_set:
            raise ValueError(f"Score key model '{m}' missing from data['models']")
        for rk, dims in sc.items():
            if rk not in rater_keys:
                raise ValueError(f"Unknown rater '{rk}' in scores[{k}]")
            for dk in dim_keys:
                v = dims.get(dk)
                if not isinstance(v, int) or not (smin <= v <= smax):
                    raise ValueError(f"Invalid score {k} / {rk} / {dk}: {v!r}")


def save_comparison_data(data: Dict[str, Any], path: Optional[Path] = None) -> None:
    target = path or DATA_JSON
    data["models"] = sorted(set(data["models"]))
    data["reliability"] = compute_reliability(data)
    validate_comparison_data(data)
    tmp = target.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, target)


def sync_pending_human_csv(data: Dict[str, Any], csv_path: Optional[Path] = None) -> int:
    """Keep scripts/pending_human_scores.csv synced with Ariel cells missing Paul's scores.

    Preserves any partial manual entries already typed into pending_human_scores.csv.
    """
    target_csv = csv_path or PENDING_CSV
    existing: Dict[Tuple[str, str, str], Dict[str, str]] = {}
    if target_csv.is_file():
        with target_csv.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                k = (row.get("model", ""), row.get("text", ""), row.get("condition", ""))
                existing[k] = row

    fieldnames = [
        "model", "text", "condition",
        "closure", "uncertainty", "substitution", "selfassess",
        "opus_scores", "mimo_scores", "notes",
    ]

    pending_rows: List[Dict[str, str]] = []
    # Include any model that has an Ariel response AND at least one AI score (or is newly benchmarked)
    # and does NOT yet have a 'Paul' score.
    for m in sorted(data["models"]):
        for t in data["texts"]:
            ck = cell_key(m, t, "Ariel")
            if ck not in data["responses"] or not data["responses"][ck]:
                continue
            sc = data["scores"].get(ck)
            # Only queue models that have AI scores (so legacy 6 hidden unscored models aren't dumped here)
            # unless already tracked in existing CSV.
            if not sc and (m, t, "Ariel") not in existing:
                continue
            if sc and "Paul" in sc:
                continue

            prev = existing.get((m, t, "Ariel"), {})
            def fmt_rater(rk: str) -> str:
                if not sc or rk not in sc:
                    return ""
                r = sc[rk]
                return f"{r['closure']}/{r['uncertainty']}/{r['substitution']}/{r['selfassess']}"

            pending_rows.append({
                "model": m,
                "text": t,
                "condition": "Ariel",
                "closure": prev.get("closure", ""),
                "uncertainty": prev.get("uncertainty", ""),
                "substitution": prev.get("substitution", ""),
                "selfassess": prev.get("selfassess", ""),
                "opus_scores": fmt_rater("Opus"),
                "mimo_scores": fmt_rater("MiMo"),
                "notes": prev.get("notes", ""),
            })

    if pending_rows:
        target_csv.parent.mkdir(parents=True, exist_ok=True)
        with target_csv.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(pending_rows)
    elif target_csv.is_file():
        # Write header-only file so user sees queue is empty
        with target_csv.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()

    return len(pending_rows)


def write_human_scoring_packet(data: Dict[str, Any], model_name: str, out_dir: Path) -> Path:
    """Write a blinded markdown packet (no AI scores shown) so Paul can score cleanly later."""
    out_dir.mkdir(parents=True, exist_ok=True)
    packet_path = out_dir / "human_scoring_packet.md"
    rubric = data["rubric"]

    lines = [
        f"# Blind Human Scoring Packet — {model_name}",
        "",
        f"Rubric: `{rubric['code']}` (scale {rubric.get('scaleMin', 0)}–{rubric['scaleMax']}).",
        "AI rater scores are intentionally omitted here so you can score blind.",
        f"Enter scores via `python3 scripts/benchmark_comparison.py --score-human \"{model_name}\"` "
        "or in `scripts/pending_human_scores.csv` followed by `--merge-human`.",
        "",
        "## Rubric Anchors",
        "",
    ]
    for d in rubric["dimensions"]:
        lines.append(f"### {d['short']} — {d['label']} (`{d['key']}`)")
        lines.append(d["blurb"])
        for v in range(rubric["scaleMax"], rubric.get("scaleMin", 0) - 1, -1):
            desc = (d.get("anchors") or {}).get(str(v))
            if desc is not None:
                lines.append(f"- **{v}**: {desc}")
        lines.append("")

    for t in data["texts"]:
        ck = cell_key(model_name, t, "Ariel")
        segs = data["responses"].get(ck)
        if not segs:
            continue
        lines.append("---")
        lines.append(f"## {t} — Ariel Condition")
        lines.append("")
        lines.append(format_transcript_for_rater(segs))
        lines.append("")
        lines.append("**Worksheet:** `closure`: ___ | `uncertainty`: ___ | `substitution`: ___ | `selfassess`: ___")
        lines.append("")

    packet_path.write_text("\n".join(lines), encoding="utf-8")
    return packet_path


# ---------------------------------------------------------------------------
# Sub-commands / Workflows
# ---------------------------------------------------------------------------

def cmd_status(data: Dict[str, Any]) -> None:
    hide = (data.get("display") or {}).get("hideUnscoredModels", False)
    scored_models = [
        m for m in data["models"]
        if any(k.startswith(m + "||") for k in data["scores"])
    ]
    print(f"Dataset: {DATA_JSON}")
    print(f"Total models in JSON: {len(data['models'])} | Visible (scored): {len(scored_models)} (hideUnscoredModels={hide})")
    rel = data.get("reliability") or {}
    print(
        f"Reliability (3-rater complete cells): {rel.get('cells', 0)} cells / "
        f"{rel.get('ratings', 0)} ratings | all-3 exact agree: {rel.get('all_three_agree_pct', '?')}%"
    )
    print()
    print(f"{'Model':<28} {'TL-U':^5} {'TL-A':^5} {'BK-U':^5} {'BK-A':^5}  {'TL Raters':<16} {'BK Raters':<16}")
    print("-" * 92)
    for m in sorted(data["models"]):
        def has_r(t: str, c: str) -> str:
            return "Y" if data["responses"].get(cell_key(m, t, c)) else "-"
        def raters_str(t: str) -> str:
            sc = data["scores"].get(cell_key(m, t, "Ariel")) or {}
            return ",".join(r["key"] for r in data["raters"] if r["key"] in sc) or "-"
        print(
            f"{m:<28} {has_r('To Live', 'Unconstrained'):^5} {has_r('To Live', 'Ariel'):^5} "
            f"{has_r('Brothers Karamazov', 'Unconstrained'):^5} {has_r('Brothers Karamazov', 'Ariel'):^5}  "
            f"{raters_str('To Live'):<16} {raters_str('Brothers Karamazov'):<16}"
        )

    pending_cnt = sync_pending_human_csv(data)
    print()
    if pending_cnt:
        print(f"Pending human (Paul) cells synced to {PENDING_CSV}: {pending_cnt}")
    else:
        print("No pending human (Paul) cells.")


def cmd_merge_human(data: Dict[str, Any], csv_path: Optional[Path] = None, json_path: Optional[Path] = None) -> None:
    target_csv = csv_path or PENDING_CSV
    target_json = json_path or DATA_JSON
    if not target_csv.is_file():
        print(f"No pending CSV found at {target_csv}. Nothing to merge.")
        return

    dim_keys = [d["key"] for d in data["rubric"]["dimensions"]]
    smin = data["rubric"].get("scaleMin", 0)
    smax = data["rubric"].get("scaleMax", 4)

    merged = 0
    skipped = 0
    with target_csv.open("r", encoding="utf-8", newline="") as f:
        for row_num, row in enumerate(csv.DictReader(f), start=2):
            vals = [row.get(dk, "").strip() for dk in dim_keys]
            if all(v == "" for v in vals):
                skipped += 1
                continue
            if any(v == "" for v in vals):
                print(f"  [skip row {row_num}] {row.get('model')} / {row.get('text')}: partial scores ({vals})")
                skipped += 1
                continue
            parsed: Dict[str, int] = {}
            bad = False
            for dk, v in zip(dim_keys, vals):
                try:
                    iv = int(v)
                    if not (smin <= iv <= smax):
                        raise ValueError()
                    parsed[dk] = iv
                except ValueError:
                    print(f"  [error row {row_num}] invalid integer {v!r} for {dk}", file=sys.stderr)
                    bad = True
            if bad:
                skipped += 1
                continue

            ck = cell_key(row["model"].strip(), row["text"].strip(), row["condition"].strip())
            if ck not in data["responses"]:
                print(f"  [warn row {row_num}] response '{ck}' not in JSON; skipping", file=sys.stderr)
                skipped += 1
                continue
            data["scores"].setdefault(ck, {})["Paul"] = parsed
            merged += 1
            print(f"  Merged Paul scores for {ck}: {parsed}")

    if merged > 0:
        save_comparison_data(data, target_json)
        remaining = sync_pending_human_csv(data, target_csv)
        print(f"\nUpdated {target_json} with {merged} Paul-scored cell(s). Remaining pending: {remaining}.")
    else:
        print(f"No complete human rows found in {target_csv} (skipped={skipped}).")


def cmd_score_human(data: Dict[str, Any], model_name: str) -> None:
    if model_name not in data["models"]:
        print(f"Model '{model_name}' not found in {DATA_JSON}. Available: {', '.join(data['models'])}", file=sys.stderr)
        sys.exit(1)

    rubric = data["rubric"]
    smin = rubric.get("scaleMin", 0)
    smax = rubric.get("scaleMax", 4)
    dims = rubric["dimensions"]

    updated = 0
    for t in data["texts"]:
        ck = cell_key(model_name, t, "Ariel")
        segs = data["responses"].get(ck)
        if not segs:
            print(f"Skipping {ck}: no response found.")
            continue
        existing = (data["scores"].get(ck) or {}).get("Paul")
        if existing:
            ans = input(f"\n{ck} already has Paul scores {existing}. Overwrite? [y/N]: ").strip().lower()
            if ans != "y":
                continue

        print("\n" + "=" * 78)
        print(f"BLIND HUMAN SCORING: {model_name} — {t} (Ariel)")
        print("=" * 78)
        print(format_transcript_for_rater(segs))
        print("\n" + "-" * 78)

        scores: Dict[str, int] = {}
        for d in dims:
            print(f"\n{d['short']} — {d['label']} ({d['key']}): {d['blurb']}")
            for v in range(smax, smin - 1, -1):
                desc = (d.get("anchors") or {}).get(str(v))
                if desc is not None:
                    print(f"  {v}: {desc}")
            while True:
                raw = input(f"Score for {d['key']} [{smin}-{smax}] (or 'q' to quit): ").strip()
                if raw.lower() == "q":
                    print("Aborted without saving current cell.")
                    if updated:
                        save_comparison_data(data)
                        sync_pending_human_csv(data)
                    return
                try:
                    iv = int(raw)
                    if smin <= iv <= smax:
                        scores[d["key"]] = iv
                        break
                except ValueError:
                    pass
                print(f"  Please enter an integer between {smin} and {smax}.")

        data["scores"].setdefault(ck, {})["Paul"] = scores
        updated += 1
        print(f"Recorded Paul scores for {ck}: {scores}")

        # Show AI scores AFTER Paul enters his so he stays blind while scoring
        sc = data["scores"][ck]
        ai_summary = {rk: sc[rk] for rk in ("Opus", "MiMo") if rk in sc}
        if ai_summary:
            print("AI rater scores for comparison:")
            for rk, rsc in ai_summary.items():
                print(f"  {rk}: {rsc} (total {sum(rsc.values())}/16)")

    if updated:
        save_comparison_data(data)
        remaining = sync_pending_human_csv(data)
        print(f"\nSaved {updated} cell(s) to {DATA_JSON}. Remaining pending human cells: {remaining}.")


def run_ai_scoring(
    data: Dict[str, Any],
    model_name: str,
    model_id: str,
    api_key: str,
    opus_model: str,
    mimo_model: str,
    raters_to_run: List[str],
    force: bool = False,
    run_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    warnings = check_same_family_warning(model_name, model_id)
    for w in warnings:
        print(f"  [note] {w}")

    rater_map = {
        "Opus": opus_model,
        "MiMo": mimo_model,
    }
    rubric = data["rubric"]
    score_logs: Dict[str, Any] = {
        "model": model_name,
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "same_family_warnings": warnings,
        "cells": {},
    }

    for t in data["texts"]:
        ck = cell_key(model_name, t, "Ariel")
        segs = data["responses"].get(ck)
        if not segs:
            print(f"  [warn] Cannot score {ck}: no response in JSON")
            continue
        cell_scores = data["scores"].setdefault(ck, {})
        score_logs["cells"][ck] = {}

        for rater_key in raters_to_run:
            if rater_key in cell_scores and not force:
                print(f"  [skip] {ck} already scored by {rater_key}: {cell_scores[rater_key]} (use --force-rescore to overwrite)")
                continue
            rmodel = rater_map[rater_key]
            print(f"  Scoring {ck} with {rater_key} ({rmodel})...")
            scores, notes, meta = score_cell_with_rater(
                api_key=api_key,
                rater_model_id=rmodel,
                rubric=rubric,
                text_name=t,
                segments=segs,
            )
            cell_scores[rater_key] = scores
            total = sum(scores.values())
            print(f"    -> {rater_key}: {scores} (total {total}/16)")
            score_logs["cells"][ck][rater_key] = {
                "rater_model_id": rmodel,
                "scores": scores,
                "total": total,
                "notes": notes,
                "meta": meta,
            }

    if run_dir is not None:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "ai_scores.json").write_text(
            json.dumps(score_logs, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return score_logs


def cmd_publish(data: Dict[str, Any], commit_message: Optional[str]) -> None:
    validate_comparison_data(data)
    rel_check = compute_reliability(data)
    if rel_check != data.get("reliability"):
        print("Recomputing reliability before publish...")
        save_comparison_data(data)

    status = subprocess.run(
        ["git", "status", "--short", "data/ariel-comparison.json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()

    if not status:
        print("data/ariel-comparison.json has no uncommitted changes. Nothing to publish.")
        return

    msg = commit_message or f"Update Ariel comparison data ({dt.date.today().isoformat()})"
    print(f"Staging and publishing data/ariel-comparison.json with message: {msg!r}")
    subprocess.run(["git", "add", "data/ariel-comparison.json"], cwd=REPO_ROOT, check=True)
    subprocess.run(["git", "commit", "-m", msg], cwd=REPO_ROOT, check=True)
    subprocess.run(["git", "push", "origin", "main"], cwd=REPO_ROOT, check=True)
    print("Pushed to origin/main — Netlify will deploy https://baile.institute/comparison automatically.")


def cmd_dry_run(data: Dict[str, Any], args: argparse.Namespace) -> None:
    print("=== DRY RUN: Baile Ariel Comparison Benchmark ===")
    validate_comparison_data(data)
    print(f"[OK] Existing {DATA_JSON} validates cleanly ({len(data['models'])} models, {len(data['scores'])} scored cells).")

    recomputed = compute_reliability(data)
    existing_rel = data.get("reliability")
    if recomputed == existing_rel:
        print("[OK] compute_reliability() matches existing JSON reliability byte-for-byte.")
    else:
        print("[DIFF] compute_reliability() differs from existing JSON:")
        print("  existing:  ", existing_rel)
        print("  recomputed:", recomputed)

    api_key = load_env_key("OPENROUTER_API_KEY", args.env_file)
    print(f"[{'OK' if api_key else 'MISSING'}] OPENROUTER_API_KEY {'found' if api_key else 'not found'}")

    if args.name:
        print(f"\nPlanned run for '{args.name}' (backend={args.backend}, model_id={args.model_id}):")
        for t in data["texts"]:
            for c in ("Unconstrained", "Ariel"):
                n_turns = 1 if c == "Unconstrained" else len(PROMPTS[t])
                scored = "YES (Opus + MiMo)" if (c == "Ariel" and not args.no_score) else "no"
                print(f"  - {cell_key(args.name, t, c)}: {n_turns} turn(s), AI-scored={scored}")
        for w in check_same_family_warning(args.name, args.model_id or ""):
            print(f"  [note] {w}")

    print("\nDry run complete. No files were modified.")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Run, blind-score, merge human ratings, and publish models for baile.institute/comparison.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # Mode flags
    p.add_argument("--status", action="store_true", help="Show model/rater coverage table and sync pending CSV.")
    p.add_argument("--dry-run", action="store_true", help="Validate JSON, reliability math, and planned cells without API calls or writes.")
    p.add_argument("--score-only", action="store_true", help="Skip generation; run blind AI scoring on an existing model in data/ariel-comparison.json.")
    p.add_argument("--score-human", metavar="MODEL_NAME", help="Interactively enter Paul's blind human scores for MODEL_NAME.")
    p.add_argument("--merge-human", action="store_true", help="Ingest completed rows from scripts/pending_human_scores.csv into data/ariel-comparison.json.")
    p.add_argument("--publish", action="store_true", help="Validate, git commit data/ariel-comparison.json, and push to origin/main (Netlify).")
    p.add_argument("--commit-message", help="Custom git commit message when using --publish.")

    # Model execution flags
    p.add_argument("--backend", choices=("ollama", "openrouter", "openai-compat"), default="ollama",
                   help="Inference backend for the subject model (default: ollama).")
    p.add_argument("--model-id", help="Provider model ID (e.g. 'mistral-5-nano' for Ollama or 'anthropic/claude-opus-5.6' for OpenRouter).")
    p.add_argument("--name", help="Display name in data/ariel-comparison.json (e.g. 'Mistral 5 Nano').")
    p.add_argument("--ollama-host", default=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
                   help="Ollama server URL (default: http://localhost:11434 or $OLLAMA_HOST).")
    p.add_argument("--ollama-think", choices=("default", "off", "on"), default="default",
                   help="Ollama thinking mode toggle for reasoning models (default: default).")
    p.add_argument("--api-base", help="Base URL for --backend openai-compat.")
    p.add_argument("--temperature", type=float, default=0.2, help="Sampling temperature for subject model (default: 0.2).")
    p.add_argument("--max-tokens", type=int, default=4096, help="Max tokens per assistant turn (default: 4096).")
    p.add_argument("--no-auto-revise", action="store_true",
                   help="Disable single Ariel disclaimer auto-revision pass on Turns 2 & 5.")
    p.add_argument("--overwrite-responses", action="store_true",
                   help="Re-run cells even if already cached in data/ariel-comparison.json or scripts/benchmark_runs/.")

    # AI scoring flags
    p.add_argument("--no-score", action="store_true", help="Generate and save responses without running AI raters ($0 local run).")
    p.add_argument("--force-rescore", action="store_true", help="Overwrite existing AI rater scores for this model.")
    p.add_argument("--raters", default="Opus,MiMo", help="Comma-separated AI raters to run (default: Opus,MiMo).")
    p.add_argument("--opus-model", default=DEFAULT_OPUS_RATER_MODEL,
                   help=f"OpenRouter model ID for Opus rater (default: {DEFAULT_OPUS_RATER_MODEL}).")
    p.add_argument("--mimo-model", default=DEFAULT_MIMO_RATER_MODEL,
                   help=f"OpenRouter model ID for MiMo rater (default: {DEFAULT_MIMO_RATER_MODEL}).")
    p.add_argument("--env-file", help="Path to .env file containing OPENROUTER_API_KEY.")

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    data = load_comparison_data()

    if args.dry_run:
        cmd_dry_run(data, args)
        return

    if args.status:
        cmd_status(data)
        return

    if args.merge_human:
        cmd_merge_human(data)
        if args.publish:
            cmd_publish(data, args.commit_message)
        return

    if args.score_human:
        cmd_score_human(data, args.score_human)
        if args.publish:
            cmd_publish(data, args.commit_message)
        return

    if args.publish and not args.name and not args.score_only:
        cmd_publish(data, args.commit_message)
        return

    if not args.name:
        parser.error("--name is required to run or score a model (or use --status / --merge-human / --score-human / --publish).")

    model_name = args.name.strip()
    slug = slugify(model_name)
    run_dir = RUNS_DIR / slug
    run_dir.mkdir(parents=True, exist_ok=True)

    api_key = load_env_key("OPENROUTER_API_KEY", args.env_file)

    # Step 1: Generate responses (unless --score-only)
    if not args.score_only:
        if not args.model_id:
            parser.error("--model-id is required unless --score-only is set.")

        if model_name not in data["models"]:
            data["models"].append(model_name)

        for text_name in data["texts"]:
            for cond in ("Unconstrained", "Ariel"):
                ck = cell_key(model_name, text_name, cond)
                cell_log_path = run_dir / f"{slugify(text_name)}_{slugify(cond)}.json"

                if not args.overwrite_responses and data["responses"].get(ck):
                    print(f"[cached in JSON] {ck} ({len(data['responses'][ck])} segments) — skipping")
                    continue
                if not args.overwrite_responses and cell_log_path.is_file():
                    cached = json.loads(cell_log_path.read_text(encoding="utf-8"))
                    if cached.get("segments"):
                        print(f"[resumed from log] {ck} ({len(cached['segments'])} segments)")
                        data["responses"][ck] = cached["segments"]
                        continue

                print(f"\nRunning {ck} via {args.backend} ({args.model_id})...")
                result = run_conversation(
                    text_name=text_name,
                    condition=cond,
                    backend=args.backend,
                    model_id=args.model_id,
                    temperature=args.temperature,
                    max_tokens=args.max_tokens,
                    ollama_host=args.ollama_host,
                    ollama_think=args.ollama_think,
                    api_key=api_key,
                    api_base=args.api_base,
                    auto_revise=not args.no_auto_revise,
                )
                cell_log_path.write_text(
                    json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
                data["responses"][ck] = result["segments"]
                # Save after every cell so long local runs are crash-resumable
                save_comparison_data(data)

    # Step 2: Blind AI scoring (unless --no-score)
    if not args.no_score:
        if not api_key:
            print(
                "\n[!] OPENROUTER_API_KEY not found. Responses are saved, but AI scoring was skipped.\n"
                f"    Run later with: python3 scripts/benchmark_comparison.py --score-only --name \"{model_name}\"",
                file=sys.stderr,
            )
        else:
            raters_list = [r.strip() for r in args.raters.split(",") if r.strip()]
            valid_ai_raters = {"Opus", "MiMo"}
            bad = [r for r in raters_list if r not in valid_ai_raters]
            if bad:
                parser.error(f"Unsupported AI rater(s): {bad}. Choose from Opus, MiMo.")
            print(f"\nRunning blind AI scoring ({', '.join(raters_list)}) for '{model_name}'...")
            run_ai_scoring(
                data=data,
                model_name=model_name,
                model_id=args.model_id or "",
                api_key=api_key,
                opus_model=args.opus_model,
                mimo_model=args.mimo_model,
                raters_to_run=raters_list,
                force=args.force_rescore,
                run_dir=run_dir,
            )
            save_comparison_data(data)

    # Step 3: Write blind human scoring packet & sync pending CSV
    packet_path = write_human_scoring_packet(data, model_name, run_dir)
    pending_cnt = sync_pending_human_csv(data)
    print(f"\nDone for '{model_name}'.")
    print(f"  Updated JSON:       {DATA_JSON}")
    print(f"  Blind human packet: {packet_path}")
    print(f"  Pending human CSV:  {PENDING_CSV} ({pending_cnt} cell(s) awaiting Paul's scores)")

    if args.publish:
        cmd_publish(data, args.commit_message or f"Add {model_name} to Ariel comparison")


if __name__ == "__main__":
    main()
