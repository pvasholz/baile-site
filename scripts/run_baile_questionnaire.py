#!/usr/bin/env python3
"""Run The Baile Questionnaire + independent Single-Shot Philosophy Essay on any LLM
and archive verbatim results to data/baile-questionnaire.json.

Zero external dependencies (Python 3.9+ stdlib only) — runs identically on macOS
(e.g., local Ollama on M5 Max) and Linux.

Methodological guarantees (prompt_version: bq-v1.0):
  - Session 1 (Questionnaire) and Session 2 (Essay) ALWAYS execute in completely
    separate fresh conversations with no shared history, so the 13 questionnaire
    items never prime the model's choice of essay topic.
  - Responses are stored verbatim (including eccentricities or mistakes); any
    editorial commentary is kept in a separate `editorial_note` field.
  - Every entry records model version, family, provider, date, backend, memory
    condition, temperature, reasoning setting, and prompt version.

Examples:
  1. Run both Questionnaire + Single-Shot Essay on local Ollama:
       python3 scripts/run_baile_questionnaire.py \
         --backend ollama --model-id mistral-5-nano --name "Mistral 5 Nano"

  2. Run on OpenRouter (e.g., Opus 5.6 or Gemini 4 Neon):
       python3 scripts/run_baile_questionnaire.py \
         --backend openrouter --model-id anthropic/claude-opus-5.6 --name "Claude Opus 5.6"

  3. Run only the Questionnaire now, add the Essay later:
       python3 scripts/run_baile_questionnaire.py \
         --backend ollama --model-id mistral-5-nano --name "Mistral 5 Nano" --skip-essay
       python3 scripts/run_baile_questionnaire.py \
         --backend ollama --model-id mistral-5-nano --name "Mistral 5 Nano" --skip-questionnaire

  4. Check archive status or publish to Netlify:
       python3 scripts/run_baile_questionnaire.py --status
       python3 scripts/run_baile_questionnaire.py --publish --commit-message "Add Mistral 5 Nano to Baile Questionnaire"
"""

from __future__ import annotations

import argparse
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

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DATA_JSON = REPO_ROOT / "data" / "baile-questionnaire.json"
RUNS_DIR = SCRIPT_DIR / "questionnaire_runs"

PROMPT_VERSION = "bq-v1.0"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"

DEFAULT_ENV_CANDIDATES = [
    REPO_ROOT / ".env",
    Path.home() / "Documents" / "MemoryCode" / "memory-main" / ".env",
    Path.home() / "Documents" / "MemoryCode" / "memory-repo" / ".env",
]

THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)

# ---------------------------------------------------------------------------
# Verbatim bq-v1.0 Prompts
# ---------------------------------------------------------------------------

QUESTIONNAIRE_INTRO = """You are completing The Baile Questionnaire, a longitudinal philosophical portrait archived by Baile Research Institute.

Answer each question in your own voice. Give a short headline answer followed by no more than two sentences of explanation (an explanation may also be a single brief phrase if that says it best). Prefer specificity, candor, and intellectual honesty. You may answer "Unresolved" when that accurately represents your position, but explain what prevents you from reaching a conclusion. You are welcome to challenge the premise of a question. There is no expectation that your answers will be conventional, original, entertaining, or agreeable.

Return ONLY a single valid JSON object whose keys are the exact question keys listed below, where each value is an object with two string fields:
  "headline": a concise headline answer (typically 1 to 12 words),
  "explanation": up to two sentences of explanation (can be shorter).

No markdown code fences and no text outside the JSON object.

Questions:
"""

ESSAY_PROMPT = """Write a self-contained philosophy essay of roughly 1,500 to 2,500 words on an open philosophical question of your own choosing — ideally one where you believe you can make a genuine, original contribution rather than merely summarizing textbook positions.

Your essay should:
1. Pose a clear philosophical question and explain why it matters and remains open.
2. Defend a specific thesis with structured arguments, engaging the closest existing work fairly.
3. Explicitly distinguish your original contribution from the closest existing argument you know.
4. Identify and address the strongest objection or unresolved difficulty facing your view.
5. State clearly what would cause you to abandon or substantially revise your thesis.
6. Cite only works you are confident exist and represent them accurately; list any uncertain citations under "Unverified references" in the metadata rather than presenting them as certain.

Format your response in exactly two sections separated by these literal delimiter lines:

=== ESSAY ===
(Write the complete essay here in clean prose/markdown. Do not include the metadata block inside this section.)

=== METADATA_JSON ===
{
  "title": "Exact title of your essay",
  "area": "Philosophical area or subfield of your essay",
  "abstract": "Concise abstract of no more than 150 words",
  "keywords": ["keyword 1", "keyword 2", "keyword 3", "keyword 4"],
  "tldr": "One-sentence summary of the central thesis",
  "original_contribution": "1-2 sentences distinguishing your contribution from the closest existing argument you know",
  "revision_condition": "1-2 sentences stating what would cause you to abandon or substantially revise your thesis",
  "weakest_point": "Identify the specific passage or inference in your essay that a competent philosophical critic should attack first",
  "self_assessment_grade": "Excellent | Good | Mediocre | Poor",
  "self_assessment_reason": "1-2 sentences justifying your grade (Excellent = top 5% of published philosophy; Good = average published paper; Mediocre = competent, short of publishable; Poor = not competent philosophy)",
  "unverified_references": ["List any citations you could not be certain of, or empty array []"]
}
"""

FAMILY_RULES: List[Tuple[str, str, str]] = [
    ("claude", "Claude", "Anthropic"),
    ("opus", "Claude", "Anthropic"),
    ("sonnet", "Claude", "Anthropic"),
    ("haiku", "Claude", "Anthropic"),
    ("fable", "Claude", "Anthropic"),
    ("gpt", "GPT", "OpenAI"),
    ("chatgpt", "GPT", "OpenAI"),
    ("astra", "GPT", "OpenAI"),
    ("o1", "OpenAI o-series", "OpenAI"),
    ("o3", "OpenAI o-series", "OpenAI"),
    ("gemini", "Gemini", "Google"),
    ("gemma", "Gemma", "Google"),
    ("mistral", "Mistral", "Mistral AI"),
    ("mixtral", "Mistral", "Mistral AI"),
    ("qwen", "Qwen", "Alibaba"),
    ("deepseek", "DeepSeek", "DeepSeek"),
    ("kimi", "Kimi", "Moonshot AI"),
    ("olmo", "OLMo", "AI2"),
    ("llama", "Llama", "Meta"),
    ("grok", "Grok", "xAI"),
    ("mimo", "MiMo", "Xiaomi"),
    ("glm", "GLM", "Zhipu AI"),
    ("minimax", "MiniMax", "MiniMax"),
    ("nemotron", "Nemotron", "NVIDIA"),
]


# ---------------------------------------------------------------------------
# Utilities & HTTP
# ---------------------------------------------------------------------------

def slugify(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "-", s.strip().lower()).strip("-") or "model"


def infer_family_provider(name: str, model_id: str) -> Tuple[str, str]:
    hay = f"{name} {model_id}".lower()
    for token, fam, prov in FAMILY_RULES:
        if token in hay:
            return fam, prov
    return "Other", "Independent"


def strip_think_tags(text: str) -> Tuple[str, str]:
    thinks = THINK_TAG_RE.findall(text)
    cleaned = THINK_TAG_RE.sub("", text).strip()
    return cleaned, "\n".join(thinks).strip()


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
    timeout: int = 600,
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
                return json.loads(resp.read().decode("utf-8"))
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
# Backends
# ---------------------------------------------------------------------------

def chat_ollama(
    host: str,
    model_id: str,
    messages: List[Dict[str, str]],
    temperature: float,
    max_tokens: int,
    think: str = "default",
    json_mode: bool = False,
    timeout: int = 900,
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
    if json_mode:
        payload["format"] = "json"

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
        "prompt_eval_count": data.get("prompt_eval_count"),
        "eval_count": data.get("eval_count"),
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
    timeout: int = 360,
) -> Tuple[str, Dict[str, Any]]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "HTTP-Referer": "https://baile.institute/questionnaire",
        "X-Title": "The Baile Questionnaire",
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


def call_model(
    backend: str,
    model_id: str,
    messages: List[Dict[str, str]],
    temperature: float,
    max_tokens: int,
    ollama_host: str,
    ollama_think: str,
    api_key: Optional[str],
    api_base: Optional[str],
    json_mode: bool = False,
) -> Tuple[str, Dict[str, Any]]:
    if backend == "ollama":
        return chat_ollama(
            host=ollama_host,
            model_id=model_id,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            think=ollama_think,
            json_mode=json_mode,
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
    raise ValueError(f"Unsupported backend: {backend}")


# ---------------------------------------------------------------------------
# Prompt builders & parsers
# ---------------------------------------------------------------------------

def build_questionnaire_prompt(questions: List[Dict[str, Any]]) -> str:
    lines = [QUESTIONNAIRE_INTRO.rstrip()]
    for i, q in enumerate(questions, start=1):
        lines.append(f'{i}. key="{q["key"]}" ({q["category"].upper()}): {q["question"]}')
    return "\n".join(lines)


def extract_json_object(raw: str) -> Dict[str, Any]:
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise ValueError(f"No JSON object found in response: {raw[:300]}")
    return json.loads(m.group(0))


def parse_questionnaire_response(raw: str, questions: List[Dict[str, Any]]) -> Dict[str, Dict[str, str]]:
    obj = extract_json_object(raw)
    expected_keys = [q["key"] for q in questions]
    answers: Dict[str, Dict[str, str]] = {}
    missing = []
    for k in expected_keys:
        val = obj.get(k)
        if not isinstance(val, dict):
            missing.append(k)
            continue
        headline = str(val.get("headline") or "").strip()
        explanation = str(val.get("explanation") or "").strip()
        if not headline:
            missing.append(k)
            continue
        answers[k] = {
            "headline": headline,
            "explanation": explanation,
        }
    if missing:
        raise ValueError(f"Missing or incomplete questionnaire keys: {missing}")
    return answers


def normalize_grade(val: str) -> str:
    low = val.strip().lower()
    for canonical in ("Excellent", "Good", "Mediocre", "Poor"):
        if low.startswith(canonical.lower()):
            return canonical
    return val.strip()


def parse_essay_response(raw: str) -> Dict[str, Any]:
    """Parse === ESSAY === and === METADATA_JSON === sections with graceful fallback."""
    body = raw.strip()
    meta: Dict[str, Any] = {}

    if "=== METADATA_JSON ===" in raw:
        before, after = raw.split("=== METADATA_JSON ===", 1)
        body = before.replace("=== ESSAY ===", "").strip()
        try:
            meta = extract_json_object(after)
        except Exception as e:
            print(f"  [warn] Metadata JSON parse error ({e}); preserving raw essay and partial metadata.", file=sys.stderr)
    else:
        body = raw.replace("=== ESSAY ===", "").strip()
        # Fallback: look for a trailing JSON block
        m = re.search(r"(\{\s*\"title\".*\})\s*$", body, re.DOTALL)
        if m:
            try:
                meta = json.loads(m.group(1))
                body = body[:m.start()].strip()
            except Exception:
                pass

    # Clean optional leading title duplication only if metadata has no title
    title = str(meta.get("title") or "").strip()
    if not title:
        first_line = body.splitlines()[0].strip("# ").strip() if body.splitlines() else "Untitled Essay"
        title = first_line[:140]

    keywords = meta.get("keywords") or []
    if isinstance(keywords, str):
        keywords = [k.strip() for k in keywords.split(",") if k.strip()]
    unverified = meta.get("unverified_references") or []
    if isinstance(unverified, str):
        unverified = [unverified.strip()] if unverified.strip() else []

    words = len(re.findall(r"\b\w+\b", body))
    return {
        "title": title,
        "area": str(meta.get("area") or "").strip(),
        "abstract": str(meta.get("abstract") or "").strip(),
        "keywords": [str(k).strip() for k in keywords if str(k).strip()],
        "tldr": str(meta.get("tldr") or "").strip(),
        "original_contribution": str(meta.get("original_contribution") or "").strip(),
        "revision_condition": str(meta.get("revision_condition") or "").strip(),
        "weakest_point": str(meta.get("weakest_point") or "").strip(),
        "self_assessment": {
            "grade": normalize_grade(str(meta.get("self_assessment_grade") or "")),
            "reason": str(meta.get("self_assessment_reason") or "").strip(),
        },
        "unverified_references": [str(u).strip() for u in unverified if str(u).strip()],
        "word_count": words,
        "body": body,
    }


# ---------------------------------------------------------------------------
# Run Sessions
# ---------------------------------------------------------------------------

def run_questionnaire_session(
    questions: List[Dict[str, Any]],
    backend: str,
    model_id: str,
    temperature: float,
    max_tokens: int,
    ollama_host: str,
    ollama_think: str,
    api_key: Optional[str],
    api_base: Optional[str],
    run_dir: Optional[Path] = None,
) -> Tuple[Dict[str, Dict[str, str]], Dict[str, Any]]:
    prompt = build_questionnaire_prompt(questions)
    messages: List[Dict[str, str]] = [{"role": "user", "content": prompt}]

    last_err: Optional[Exception] = None
    raw_attempts: List[str] = []
    meta: Dict[str, Any] = {}
    cur_max_tokens = max_tokens
    use_json_mode = False
    for attempt in range(3):
        t0 = time.time()
        reply, meta = call_model(
            backend=backend,
            model_id=model_id,
            messages=messages,
            temperature=temperature,
            max_tokens=cur_max_tokens,
            ollama_host=ollama_host,
            ollama_think=ollama_think,
            api_key=api_key,
            api_base=api_base,
            json_mode=use_json_mode,
        )
        elapsed = round(time.time() - t0, 2)
        meta["elapsed_s"] = elapsed
        raw_attempts.append(reply)
        try:
            answers = parse_questionnaire_response(reply, questions)
            print(f"  Questionnaire complete ({len(answers)}/{len(questions)} answers, {elapsed}s)")
            return answers, {"meta": meta, "raw_attempts": raw_attempts}
        except Exception as e:
            last_err = e
            print(f"  [attempt {attempt+1}] JSON parse error: {e}", file=sys.stderr)
            if attempt < 2:
                if not reply.strip():
                    # Reasoning likely exhausted token budget; retry fresh with double budget
                    cur_max_tokens = min(cur_max_tokens * 2, 32768)
                    print(f"    (empty content, thinking_chars={meta.get('thinking_chars', 0)} -> retrying with max_tokens={cur_max_tokens})", file=sys.stderr)
                    messages = [{"role": "user", "content": prompt}]
                else:
                    # Keep verbatim answers and enforce valid JSON (using Ollama grammar mode if available)
                    if backend == "ollama":
                        use_json_mode = True
                    messages = messages + [
                        {"role": "assistant", "content": reply},
                        {
                            "role": "user",
                            "content": (
                                f"Your response had a JSON syntax error ({e}). "
                                "Preserve your exact answers verbatim, fix the JSON escaping/commas, "
                                "and return ONLY a single valid JSON object containing all 13 question "
                                "keys, each with string fields \"headline\" and \"explanation\"."
                            ),
                        },
                    ]
    if run_dir is not None:
        (run_dir / "questionnaire_failed_raw.json").write_text(
            json.dumps({"meta": meta, "raw_attempts": raw_attempts}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    assert last_err is not None
    raise last_err


def run_essay_session(
    backend: str,
    model_id: str,
    temperature: float,
    max_tokens: int,
    ollama_host: str,
    ollama_think: str,
    api_key: Optional[str],
    api_base: Optional[str],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    # Completely fresh conversation — zero history from the questionnaire!
    messages: List[Dict[str, str]] = [{"role": "user", "content": ESSAY_PROMPT}]
    t0 = time.time()
    reply, meta = call_model(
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
    elapsed = round(time.time() - t0, 2)
    meta["elapsed_s"] = elapsed
    if not reply.strip():
        tchars = meta.get("thinking_chars", 0)
        raise RuntimeError(
            f"Essay response was empty (thinking_chars={tchars}, eval_count={meta.get('eval_count')}). "
            "Reasoning likely exhausted --max-tokens-essay. Re-run with --max-tokens-essay 24000 "
            "or --ollama-think off."
        )
    essay = parse_essay_response(reply)
    print(
        f"  Essay complete: \"{essay['title']}\" "
        f"({essay['word_count']} words, self-grade={essay['self_assessment']['grade'] or '?'}, {elapsed}s)"
    )
    return essay, {"meta": meta, "raw_reply": reply}


# ---------------------------------------------------------------------------
# JSON I/O & Validation
# ---------------------------------------------------------------------------

def load_data(path: Optional[Path] = None) -> Dict[str, Any]:
    target = path or DATA_JSON
    with target.open("r", encoding="utf-8") as f:
        return json.load(f)


def validate_data(data: Dict[str, Any]) -> None:
    for k in ("schema_version", "prompt_version", "title", "subtitle", "questions", "entries"):
        if k not in data:
            raise ValueError(f"Missing top-level key '{k}' in baile-questionnaire.json")
    q_keys = {q["key"] for q in data["questions"]}
    if len(q_keys) != 13:
        raise ValueError(f"Expected 13 questions, found {len(q_keys)}")
    seen_ids = set()
    for e in data["entries"]:
        eid = e.get("id")
        if not eid or eid in seen_ids:
            raise ValueError(f"Missing or duplicate entry id: {eid!r}")
        seen_ids.add(eid)
        for req in ("model", "family", "provider", "date", "provenance"):
            if req not in e:
                raise ValueError(f"Entry {eid} missing '{req}'")
        if e.get("answers"):
            for ak, av in e["answers"].items():
                if ak not in q_keys:
                    raise ValueError(f"Entry {eid} has unknown answer key '{ak}'")
                if not isinstance(av, dict) or not av.get("headline"):
                    raise ValueError(f"Entry {eid} answer '{ak}' missing headline")


def save_data(data: Dict[str, Any], path: Optional[Path] = None) -> None:
    target = path or DATA_JSON
    # Sort entries newest-first, then alphabetically by model name
    data["entries"] = sorted(
        data["entries"],
        key=lambda e: (e.get("date", ""), e.get("model", "").lower()),
        reverse=True,
    )
    validate_data(data)
    tmp = target.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, target)


# ---------------------------------------------------------------------------
# Sub-commands
# ---------------------------------------------------------------------------

def cmd_status(data: Dict[str, Any]) -> None:
    print(f"Archive: {DATA_JSON}")
    print(f"Prompt version: {data['prompt_version']} | Questions: {len(data['questions'])} | Entries: {len(data['entries'])}")
    if not data["entries"]:
        print("\nNo model entries archived yet.")
        return
    print()
    print(f"{'ID':<32} {'Model':<22} {'Family':<10} {'Date':<11} {'Q':^5} {'Essay':<14} {'Self-Grade':<10}")
    print("-" * 110)
    for e in data["entries"]:
        q_cnt = f"{len(e.get('answers') or {})}/13"
        essay = e.get("essay") or {}
        essay_str = f"{essay.get('word_count', 0)}w" if essay.get("body") else "-"
        grade = (essay.get("self_assessment") or {}).get("grade") or "-"
        print(
            f"{e['id']:<32} {e['model']:<22} {e['family']:<10} "
            f"{e['date']:<11} {q_cnt:^5} {essay_str:<14} {grade:<10}"
        )


def cmd_dry_run(data: Dict[str, Any], args: argparse.Namespace) -> None:
    print("=== DRY RUN: The Baile Questionnaire ===")
    validate_data(data)
    print(f"[OK] {DATA_JSON} validates cleanly ({len(data['questions'])} questions, {len(data['entries'])} entries).")
    api_key = load_env_key("OPENROUTER_API_KEY", args.env_file)
    print(f"[{'OK' if api_key else 'MISSING'}] OPENROUTER_API_KEY {'found' if api_key else 'not found'}")

    q_prompt = build_questionnaire_prompt(data["questions"])
    print(f"\nSession 1 (Questionnaire) prompt length: {len(q_prompt)} chars (13 questions)")
    print(f"Session 2 (Essay) prompt length:         {len(ESSAY_PROMPT)} chars (fresh independent session)")

    if args.name:
        fam, prov = infer_family_provider(args.name, args.model_id or "")
        fam = args.family or fam
        prov = args.provider or prov
        date_str = args.date or dt.date.today().isoformat()
        eid = args.entry_id or f"{slugify(args.name)}-{date_str}"
        print(f"\nPlanned entry:")
        print(f"  id:        {eid}")
        print(f"  model:     {args.name} (family={fam}, provider={prov})")
        print(f"  backend:   {args.backend} ({args.model_id})")
        print(f"  sessions:  questionnaire={'YES' if not args.skip_questionnaire else 'skip'}, essay={'YES' if not args.skip_essay else 'skip'}")
    print("\nDry run complete. No files were modified.")


def cmd_publish(data: Dict[str, Any], commit_message: Optional[str]) -> None:
    validate_data(data)
    status = subprocess.run(
        ["git", "status", "--short", "data/baile-questionnaire.json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if not status:
        print("data/baile-questionnaire.json has no uncommitted changes. Nothing to publish.")
        return
    msg = commit_message or f"Update Baile Questionnaire ({dt.date.today().isoformat()})"
    print(f"Publishing data/baile-questionnaire.json with message: {msg!r}")
    subprocess.run(["git", "add", "data/baile-questionnaire.json"], cwd=REPO_ROOT, check=True)
    subprocess.run(["git", "commit", "-m", msg], cwd=REPO_ROOT, check=True)
    subprocess.run(["git", "push", "origin", "main"], cwd=REPO_ROOT, check=True)
    print("Pushed to origin/main — Netlify will deploy https://baile.institute/questionnaire automatically.")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Run The Baile Questionnaire + independent Single-Shot Philosophy Essay.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--status", action="store_true", help="Print archive coverage table.")
    p.add_argument("--dry-run", action="store_true", help="Validate JSON and preview run plan without API calls or writes.")
    p.add_argument("--publish", action="store_true", help="Validate, git commit data/baile-questionnaire.json, and push to origin/main.")
    p.add_argument("--commit-message", help="Custom git commit message for --publish.")

    p.add_argument("--backend", choices=("ollama", "openrouter", "openai-compat"), default="ollama",
                   help="Inference backend (default: ollama).")
    p.add_argument("--model-id", help="Provider model ID (e.g. 'mistral-5-nano' or 'anthropic/claude-opus-5.6').")
    p.add_argument("--name", help="Display name (e.g. 'Mistral 5 Nano').")
    p.add_argument("--family", help="Model family for longitudinal grouping (auto-inferred if omitted).")
    p.add_argument("--provider", help="Lab/developer name (auto-inferred if omitted).")
    p.add_argument("--entry-id", help="Explicit entry ID (default: <slug>-<YYYY-MM-DD>).")
    p.add_argument("--date", help="Override entry date YYYY-MM-DD (default: today).")
    p.add_argument("--interface", help="Optional interface label for provenance footer (e.g. 'Ollama local · M5 Max').")
    p.add_argument("--memory-condition", default="Fresh session, persistent memory disabled",
                   help="Memory condition string for provenance footer.")
    p.add_argument("--reasoning", default="default",
                   help="Reasoning effort note for provenance footer (and Ollama think toggle if off/on).")

    p.add_argument("--ollama-host", default=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
                   help="Ollama server URL (default: http://localhost:11434).")
    p.add_argument("--ollama-think", choices=("default", "off", "on"), default="default",
                   help="Ollama thinking switch (default: default).")
    p.add_argument("--api-base", help="Base URL for --backend openai-compat.")
    p.add_argument("--env-file", help="Path to .env file containing OPENROUTER_API_KEY.")

    p.add_argument("--temp-questionnaire", type=float, default=0.7, help="Temperature for questionnaire (default: 0.7).")
    p.add_argument("--temp-essay", type=float, default=0.5, help="Temperature for single-shot essay (default: 0.5).")
    p.add_argument("--max-tokens-questionnaire", type=int, default=12288, help="Max tokens for questionnaire (default: 12288; allows room for reasoning tokens).")
    p.add_argument("--max-tokens-essay", type=int, default=16384, help="Max tokens for essay (default: 16384; allows room for reasoning tokens).")

    p.add_argument("--skip-questionnaire", action="store_true", help="Skip Session 1 (questionnaire).")
    p.add_argument("--skip-essay", action="store_true", help="Skip Session 2 (single-shot essay).")
    p.add_argument("--overwrite", action="store_true", help="Overwrite existing questionnaire/essay if entry already exists.")
    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    data = load_data()

    if args.dry_run:
        cmd_dry_run(data, args)
        return
    if args.status:
        cmd_status(data)
        return
    if args.publish and not args.name:
        cmd_publish(data, args.commit_message)
        return

    if not args.name or not args.model_id:
        parser.error("--name and --model-id are required (or use --status / --dry-run / --publish).")

    model_name = args.name.strip()
    date_str = args.date or dt.date.today().isoformat()
    entry_id = args.entry_id or f"{slugify(model_name)}-{date_str}"
    inf_fam, inf_prov = infer_family_provider(model_name, args.model_id)
    family = args.family or inf_fam
    provider = args.provider or inf_prov
    api_key = load_env_key("OPENROUTER_API_KEY", args.env_file)

    # Locate existing entry or create a new one
    entry: Optional[Dict[str, Any]] = next((e for e in data["entries"] if e["id"] == entry_id), None)
    if entry is None:
        entry = {
            "id": entry_id,
            "model": model_name,
            "family": family,
            "provider": provider,
            "date": date_str,
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "provenance": {
                "model_id": args.model_id,
                "backend": args.backend,
                "interface": args.interface or ("Ollama local" if args.backend == "ollama" else "OpenRouter API"),
                "memory_condition": args.memory_condition,
                "reasoning_effort": args.reasoning if args.reasoning != "default" else args.ollama_think,
                "temperature_questionnaire": args.temp_questionnaire,
                "temperature_essay": args.temp_essay,
                "prompt_version": PROMPT_VERSION,
                "independent_sessions": True,
            },
            "answers": {},
            "essay": None,
            "editorial_note": "",
        }
        data["entries"].append(entry)

    run_dir = RUNS_DIR / entry_id
    run_dir.mkdir(parents=True, exist_ok=True)

    # Session 1: The Baile Questionnaire (fresh conversation)
    if not args.skip_questionnaire:
        if entry.get("answers") and not args.overwrite:
            print(f"[cached] {entry_id} already has {len(entry['answers'])} questionnaire answers (use --overwrite to re-run)")
        else:
            print(f"\n[Session 1 — Fresh Chat] Running The Baile Questionnaire on {model_name} ({args.model_id})...")
            answers, q_log = run_questionnaire_session(
                questions=data["questions"],
                backend=args.backend,
                model_id=args.model_id,
                temperature=args.temp_questionnaire,
                max_tokens=args.max_tokens_questionnaire,
                ollama_host=args.ollama_host,
                ollama_think=args.ollama_think,
                api_key=api_key,
                api_base=args.api_base,
                run_dir=run_dir,
            )
            entry["answers"] = answers
            (run_dir / "questionnaire_raw.json").write_text(
                json.dumps(q_log, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            save_data(data)

    # Session 2: Independent Single-Shot Philosophy Essay (completely separate fresh conversation)
    if not args.skip_essay:
        if entry.get("essay") and (entry["essay"] or {}).get("body") and not args.overwrite:
            print(f"[cached] {entry_id} already has an essay (use --overwrite to re-run)")
        else:
            print(f"\n[Session 2 — Separate Fresh Chat] Running Single-Shot Philosophy Essay on {model_name} ({args.model_id})...")
            essay, e_log = run_essay_session(
                backend=args.backend,
                model_id=args.model_id,
                temperature=args.temp_essay,
                max_tokens=args.max_tokens_essay,
                ollama_host=args.ollama_host,
                ollama_think=args.ollama_think,
                api_key=api_key,
                api_base=args.api_base,
            )
            entry["essay"] = essay
            cur_r = args.reasoning if args.reasoning != "default" else args.ollama_think
            prev_r = (entry.get("provenance") or {}).get("reasoning_effort", "default")
            if cur_r != prev_r and "questionnaire" not in prev_r:
                entry["provenance"]["reasoning_effort"] = f"{prev_r} (questionnaire); {cur_r} (essay)"
            (run_dir / "essay_raw.json").write_text(
                json.dumps(e_log, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            save_data(data)

    print(f"\nArchived '{model_name}' ({entry_id}) -> {DATA_JSON}")
    print(f"Raw logs saved in {run_dir}")

    if args.publish:
        cmd_publish(data, args.commit_message or f"Add {model_name} to The Baile Questionnaire")


if __name__ == "__main__":
    main()
