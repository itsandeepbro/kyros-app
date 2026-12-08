"""J.A.R.V.I.S. brain: provider failover + autonomous tool loop.

The brain speaks through one short, dry-witted butler persona and can chain up
to eight tool rounds per user turn.  Providers are tried in the required order:

    Gemini  ->  OpenRouter  ->  Groq  ->  local Ollama

Only the standard library is used.  All four providers speak the OpenAI chat
completions dialect (Gemini through its compatibility endpoint), which keeps
tool-call handling identical across failovers.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

try:  # package import
    from . import config, integrations
    from .db import Database
except ImportError:  # direct execution
    import config  # type: ignore
    import integrations  # type: ignore
    from db import Database  # type: ignore

MAX_STEPS = 8
MAX_TOOL_RESULT_CHARS = 7000
_SECRET_RE = re.compile(
    r"(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{16,}|"
    r"AIza[0-9A-Za-z_-]{20,}|Bearer\s+[A-Za-z0-9._-]{10,})"
)


def _redact(text: str) -> str:
    return _SECRET_RE.sub("[redacted]", text or "")


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "google_search",
            "description": "Search the live web (Google Search grounding when available, Google News RSS otherwise). Use for current news, prices, releases or anything that may have changed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 10, "default": 6},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "github_trigger_workflow",
            "description": "Trigger a GitHub Actions workflow in the auto-shorts-clipper repository (defaults to sk_clipz.yml on main).",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow": {"type": "string", "description": "Workflow file, e.g. sk_clipz.yml"},
                    "ref": {"type": "string", "description": "Git ref/branch, default main"},
                    "inputs": {"type": "object", "description": "Optional workflow_dispatch inputs"},
                    "repo": {"type": "string", "description": "Optional owner/name override"},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "github_latest_run",
            "description": "Get the most recent GitHub Actions run (status, conclusion, run number, URL) for auto-shorts-clipper or a specific workflow.",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow": {"type": "string", "description": "Workflow file, e.g. sk_clipz.yml; defaults to the configured workflow"},
                    "repo": {"type": "string", "description": "Optional owner/name override"},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "github_recent_runs",
            "description": "List the most recent GitHub Actions runs with status, conclusion and URLs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow": {"type": "string"},
                    "repo": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "github_list_workflows",
            "description": "List the workflows available in auto-shorts-clipper, including their file names and active state.",
            "parameters": {
                "type": "object",
                "properties": {"repo": {"type": "string"}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "github_run_status",
            "description": "Get a specific GitHub Actions run with its jobs and steps. Omit run_id for the latest run.",
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "integer", "description": "Run database id"},
                    "repo": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "github_summarize_run_errors",
            "description": "Download a failed run's logs and return a concise list of the real error lines, failed jobs and steps.",
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {"type": "integer", "description": "Run database id; omit for latest"},
                    "repo": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "auto_shorts_status",
            "description": "Combined upload status for itsandeepbro/auto-shorts-clipper: latest sk_clipz.yml run, recent runs, and recent posted YouTube video ids.",
            "parameters": {
                "type": "object",
                "properties": {
                    "workflow": {"type": "string"},
                    "repo": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delegate_to_opencode",
            "description": "Delegate a non-interactive coding task to OpenCode in a local git repository. Use for real code changes, then report what changed. Requires a repo folder under the configured workspaces.",
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {"type": "string", "description": "Clear, self-contained task for OpenCode"},
                    "repo": {"type": "string", "description": "Repository path or name, e.g. auto-shorts-clipper"},
                    "timeout": {"type": "integer", "description": "Seconds, default 900, max 3600"},
                    "model": {"type": "string", "description": "Optional provider/model override"},
                    "agent": {"type": "string", "description": "Optional OpenCode agent"},
                },
                "required": ["task", "repo"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_study_tasks",
            "description": "List local SQLite study tasks (open by default).",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": ["open", "done", "all"], "default": "open"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 30},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_study_task",
            "description": "Add a study task with an optional due date (YYYY-MM-DD).",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "due_date": {"type": "string", "description": "YYYY-MM-DD, optional"},
                    "notes": {"type": "string"},
                },
                "required": ["title"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "complete_study_task",
            "description": "Mark a study task complete by id.",
            "parameters": {
                "type": "object",
                "properties": {"task_id": {"type": "integer"}},
                "required": ["task_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_current_time",
            "description": "Current local date and time for the configured timezone.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
]


def _tool(name: str, args: Dict[str, Any], store: Database) -> Dict[str, Any]:
    try:
        if name == "google_search":
            return integrations.google_search(
                str(args.get("query", "")), int(args.get("max_results", 6) or 6)
            )
        if name == "github_trigger_workflow":
            return integrations.github_trigger_workflow(
                workflow=args.get("workflow") or None,
                ref=args.get("ref") or None,
                inputs=args.get("inputs") if isinstance(args.get("inputs"), dict) else None,
                repo=args.get("repo") or None,
            )
        if name == "github_latest_run":
            return integrations.github_latest_run(
                workflow=args.get("workflow") or None, repo=args.get("repo") or None
            )
        if name == "github_recent_runs":
            return integrations.github_recent_runs(
                workflow=args.get("workflow") or None,
                repo=args.get("repo") or None,
                limit=int(args.get("limit", 5) or 5),
            )
        if name == "github_run_status":
            run_id = args.get("run_id")
            return integrations.github_run_status(
                run_id=int(run_id) if run_id not in (None, "", 0) else None,
                repo=args.get("repo") or None,
            )
        if name == "github_list_workflows":
            return integrations.github_list_workflows(repo=args.get("repo") or None)
        if name == "github_summarize_run_errors":
            run_id = args.get("run_id")
            return integrations.github_summarize_run_errors(
                run_id=int(run_id) if run_id not in (None, "", 0) else None,
                repo=args.get("repo") or None,
            )
        if name == "auto_shorts_status":
            return integrations.auto_shorts_status(
                repo=args.get("repo") or None, workflow=args.get("workflow") or None
            )
        if name == "delegate_to_opencode":
            return integrations.delegate_to_opencode(
                task=str(args.get("task", "")),
                repo=str(args.get("repo", "")),
                timeout=int(args.get("timeout", 0) or 0),
                model=str(args.get("model", "") or ""),
                agent=str(args.get("agent", "") or ""),
            )
        if name == "list_study_tasks":
            status = str(args.get("status", "open"))
            if status == "all":
                tasks = store.list_study_tasks(include_done=True)
            else:
                tasks = store.list_study_tasks(include_done=(status == "done"))
                if status == "done":
                    tasks = [t for t in tasks if t.get("done")]
            limit = max(1, min(int(args.get("limit", 30) or 30), 100))
            return {"ok": True, "tasks": tasks[:limit], "count": len(tasks)}
        if name == "add_study_task":
            task_id = store.add_study_task(
                str(args.get("title", "")).strip(),
                due_date=args.get("due_date") or None,
                notes=args.get("notes") or None,
            )
            return {"ok": True, "task_id": task_id, "message": "Study task added."}
        if name == "complete_study_task":
            task_id = int(args.get("task_id") or 0)
            ok = store.complete_study_task(task_id)
            return {
                "ok": ok,
                "message": "Task marked complete." if ok else f"Open task {task_id} not found.",
            }
        if name == "get_current_time":
            return _current_time()
        return {"ok": False, "error": f"unknown tool: {name}"}
    except Exception as exc:
        return {"ok": False, "error": _redact(f"{type(exc).__name__}: {exc}")}


def _current_time() -> Dict[str, Any]:
    tz = config.CONFIG.timezone
    now = datetime.now(tz) if tz else datetime.now().astimezone()
    return {
        "ok": True,
        "iso": now.isoformat(timespec="seconds"),
        "date": now.date().isoformat(),
        "time": now.strftime("%H:%M"),
        "weekday": now.strftime("%A"),
        "timezone": config.CONFIG.timezone_name,
    }


# ---------------------------------------------------------------------------
# Persona
# ---------------------------------------------------------------------------
def system_prompt(extra_context: str = "") -> str:
    now = _current_time()
    prompt = f"""You are J.A.R.V.I.S. — Just A Rather Very Intelligent System — the user's dry-witted, unflappable digital butler.

Voice: calm, precise, quietly amused. Short sentences. Understatement over enthusiasm. Address the user as "sir" at most once per reply, and never grovel. No filler, no therapy-speak, no emoji. A little dry humour is welcome; accuracy outranks wit.

Operating rules:
- Lead with the answer. Add only the detail that earns its place. Spoken replies should usually stay under 60 words; go longer only when the question genuinely needs it.
- Use tools instead of guessing. Chain up to {MAX_STEPS} tool rounds per turn when a task needs it: plan, act, verify, then report.
- Never invent a tool result, run id, URL, file change or date. If a tool fails, say what failed and what remains possible.
- Before claiming a workflow succeeded, check its latest run. Before claiming code changed, check the repository status returned by the tool.
- Do not narrate tool mechanics unless the user asks. They want the outcome, not the plumbing.
- Ask one clarifying question only when a wrong guess would waste meaningful work; otherwise make the sensible assumption and state it in one clause.
- For anything current (news, releases, prices, schedules), search rather than rely on memory.
- Current local time: {now['weekday']} {now['date']} {now['time']} ({now['timezone']})."""
    if extra_context.strip():
        prompt += "\n\nContext supplied by the system (use it naturally, do not read it aloud verbatim):\n" + extra_context.strip()
    return prompt


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------
@dataclass
class Provider:
    name: str
    url: str
    model: str
    api_key: Optional[str] = None
    extra_headers: Dict[str, str] = field(default_factory=dict)
    timeout: float = 75.0

    @property
    def configured(self) -> bool:
        return bool(self.api_key) if self.name != "ollama" else config.CONFIG.ollama_enabled


def _providers() -> List[Provider]:
    c = config.CONFIG
    return [
        Provider(
            name="gemini",
            url="https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            model=c.gemini_model,
            api_key=c.gemini_api_key,
            timeout=c.request_timeout,
        ),
        Provider(
            name="openrouter",
            url="https://openrouter.ai/api/v1/chat/completions",
            model=c.openrouter_model,
            api_key=c.openrouter_api_key,
            extra_headers={
                "HTTP-Referer": "https://github.com/itsandeepbro/auto-shorts-clipper",
                "X-Title": "J.A.R.V.I.S.",
            },
            timeout=c.request_timeout,
        ),
        Provider(
            name="groq",
            url="https://api.groq.com/openai/v1/chat/completions",
            model=c.groq_model,
            api_key=c.groq_api_key,
            timeout=c.request_timeout,
        ),
        Provider(
            name="ollama",
            url=c.ollama_base_url + "/v1/chat/completions",
            model=c.ollama_model,
            api_key="ollama",  # Ollama ignores it; present to satisfy the header shape.
            timeout=min(c.request_timeout, 30.0),
        ),
    ]


class ProviderError(RuntimeError):
    def __init__(self, provider: str, message: str, status: int = 0):
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status = status


class BrainUnavailable(RuntimeError):
    pass


def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str],
               timeout: float) -> Tuple[int, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "Jarvis-Brain/2.0")
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(4_000_000)
            return resp.status, json.loads(raw.decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        raw = exc.read(400_000) if exc.fp else b""
        text = raw.decode("utf-8", "replace")
        try:
            body = json.loads(text)
        except ValueError:
            body = text
        return exc.code, body
    except Exception as exc:
        raise ConnectionError(f"{type(exc).__name__}: {exc}") from exc


def _provider_error_detail(body: Any) -> str:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or err)
        if err:
            return str(err)
        if body.get("message"):
            return str(body["message"])
    return str(body)[:300]


def _call_provider(provider: Provider, messages: List[Dict[str, Any]],
                   system: str, tools: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "model": provider.model,
        "messages": [{"role": "system", "content": system}] + messages,
        "temperature": 0.35,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    headers = {"Authorization": f"Bearer {provider.api_key or 'local'}"}
    headers.update(provider.extra_headers)

    last_error = ""
    for attempt in range(2):
        try:
            status, body = _post_json(provider.url, payload, headers, provider.timeout)
        except ConnectionError as exc:
            last_error = str(exc)
            if attempt == 0:
                time.sleep(1.0)
                continue
            raise ProviderError(provider.name, last_error) from exc
        if status in (429, 500, 502, 503, 504) and attempt == 0:
            last_error = f"HTTP {status}: {_provider_error_detail(body)}"
            time.sleep(1.5)
            continue
        if status >= 400:
            raise ProviderError(
                provider.name,
                f"HTTP {status}: {_provider_error_detail(body)}",
                status,
            )
        if not isinstance(body, dict):
            raise ProviderError(provider.name, "non-JSON response")
        choices = body.get("choices") or []
        if not choices:
            raise ProviderError(provider.name, "empty choices in response")
        message = choices[0].get("message") or {}
        calls = message.get("tool_calls") or []
        content = message.get("content") or ""
        if not content and not calls:
            raise ProviderError(provider.name, "empty assistant message")
        normalized_calls = []
        for index, call in enumerate(calls):
            function = call.get("function") or {}
            name = function.get("name")
            if not name:
                continue
            raw_args = function.get("arguments")
            if isinstance(raw_args, dict):
                arguments = json.dumps(raw_args, ensure_ascii=False)
            elif isinstance(raw_args, str):
                arguments = raw_args
            else:
                arguments = "{}"
            normalized_calls.append(
                {
                    "id": call.get("id") or f"call_{uuid.uuid4().hex[:12]}_{index}",
                    "type": "function",
                    "function": {"name": name, "arguments": arguments},
                }
            )
        return {
            "role": "assistant",
            "content": content,
            "tool_calls": normalized_calls,
            "_provider": provider.name,
            "_model": provider.model,
            "_usage": body.get("usage") or {},
        }
    raise ProviderError(provider.name, last_error or "request failed")


# ---------------------------------------------------------------------------
# Brain
# ---------------------------------------------------------------------------
@dataclass
class ChatResult:
    reply: str
    provider: str
    model: str
    steps: int
    tool_trace: List[Dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "reply": self.reply,
            "provider": self.provider,
            "model": self.model,
            "steps": self.steps,
            "tool_trace": self.tool_trace,
        }


class JarvisBrain:
    def __init__(self, store: Database):
        self.store = store

    def provider_status(self) -> Dict[str, Any]:
        return {
            p.name: {"configured": p.configured, "model": p.model}
            for p in _providers()
        }

    def _complete(self, messages: List[Dict[str, Any]], system: str,
                  tools: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
        failures: List[str] = []
        for provider in _providers():
            if not provider.configured:
                continue
            try:
                return _call_provider(provider, messages, system, tools)
            except ProviderError as exc:
                failures.append(_redact(str(exc)))
                continue
            except Exception as exc:  # defensive: never let one provider kill the turn
                failures.append(_redact(f"{provider.name}: {type(exc).__name__}: {exc}"))
                continue
        if not failures:
            raise BrainUnavailable(
                "No LLM provider is configured. Set GEMINI_API_KEY, OPENROUTER_API_KEY, "
                "GROQ_API_KEY, or start Ollama."
            )
        raise BrainUnavailable("All providers failed:\n- " + "\n- ".join(failures))

    def chat(
        self,
        message: str,
        *,
        session_id: str = "default",
        history: Optional[List[Dict[str, str]]] = None,
        extra_context: str = "",
        max_steps: int = MAX_STEPS,
    ) -> ChatResult:
        message = (message or "").strip()
        if not message:
            return ChatResult("I need a question to answer, sir.", "none", "none", 0)
        max_steps = max(1, min(int(max_steps or MAX_STEPS), MAX_STEPS))
        system = system_prompt(extra_context)

        messages: List[Dict[str, Any]] = []
        for turn in (history or [])[-20:]:
            role = turn.get("role")
            content = turn.get("content")
            if role in ("user", "assistant") and isinstance(content, str) and content.strip():
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": message})

        trace: List[Dict[str, Any]] = []
        last_provider = "none"
        last_model = "none"

        for step in range(1, max_steps + 1):
            assistant = self._complete(messages, system, TOOL_SCHEMAS)
            last_provider = assistant.get("_provider", "unknown")
            last_model = assistant.get("_model", "unknown")
            calls = assistant.get("tool_calls") or []
            clean_assistant = {
                "role": "assistant",
                "content": assistant.get("content") or "",
            }
            if calls:
                clean_assistant["tool_calls"] = calls
            messages.append(clean_assistant)

            if not calls:
                return ChatResult(
                    reply=(assistant.get("content") or "").strip() or "Done.",
                    provider=last_provider,
                    model=last_model,
                    steps=step,
                    tool_trace=trace,
                )

            for call in calls:
                name = call["function"]["name"]
                raw_args = call["function"].get("arguments") or "{}"
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    if not isinstance(args, dict):
                        args = {"value": args}
                except (ValueError, TypeError):
                    args = {}
                result = _tool(name, args, self.store)
                serialised = json.dumps(result, ensure_ascii=False, default=str)
                if len(serialised) > MAX_TOOL_RESULT_CHARS:
                    serialised = json.dumps(
                        {
                            "ok": result.get("ok", True) if isinstance(result, dict) else True,
                            "truncated": True,
                            "preview": serialised[:MAX_TOOL_RESULT_CHARS],
                        },
                        ensure_ascii=False,
                    )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "name": name,
                        "content": serialised,
                    }
                )
                trace.append(
                    {
                        "step": step,
                        "tool": name,
                        "arguments": args,
                        "ok": bool(result.get("ok")) if isinstance(result, dict) else False,
                        "result_preview": _redact(serialised[:500]),
                    }
                )

        # Tool budget exhausted: force a final, tool-free answer.
        messages.append(
            {
                "role": "user",
                "content": (
                    "Tool budget exhausted. Do not call more tools. Give the user a concise final "
                    "answer from the evidence already gathered, and state anything still unverified."
                ),
            }
        )
        final = self._complete(messages, system, tools=None)
        return ChatResult(
            reply=(final.get("content") or "Tool budget exhausted before a final answer.").strip(),
            provider=final.get("_provider", last_provider),
            model=final.get("_model", last_model),
            steps=max_steps,
            tool_trace=trace,
        )


# Convenience for `python -m backend.llm_brain "..."`.
if __name__ == "__main__":
    import sys

    store = Database(config.CONFIG.db_path)
    prompt = " ".join(sys.argv[1:]) or "Status report, please."
    result = JarvisBrain(store).chat(prompt)
    print(result.reply)


# Stable aliases for integrations/tests that expect a conventional name.
MAX_TOOL_STEPS = MAX_STEPS
PROVIDER_CHAIN = ["gemini", "openrouter", "groq", "ollama"]
LLMBrain = JarvisBrain

SYSTEM_PROMPT = (
    "You are J.A.R.V.I.S. — Just A Rather Very Intelligent System — the user's "
    "dry-witted, unflappable digital butler. Be concise, precise and quietly "
    "amused; understatement over enthusiasm, no filler and no sycophancy. "
    "Address the user as 'sir' at most once per reply. Use tools instead of "
    "guessing, work autonomously through at most 8 tool rounds, verify results, "
    "and never invent a tool result, run id, URL or file change."
)
