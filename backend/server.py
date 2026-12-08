"""J.A.R.V.I.S. HTTP backend + daily briefing scheduler.

Run:
    python3 backend/server.py
    python3 -m backend.server

Endpoints (JSON unless noted):
    GET  /health
    POST /api/chat                 {"message": "...", "session_id": "..."}
    GET  /api/briefing/latest
    GET  /api/briefing/pending     ?consume=1
    POST /api/briefing/generate
    GET  /api/tts/pending          ?consume=1   (for the next TTS session)
    GET  /api/study/tasks          ?include_done=1
    POST /api/study/tasks          {"title": "...", "due_date": "YYYY-MM-DD"}
    POST /api/study/tasks/<id>/complete
    GET  /api/github/latest        ?workflow=sk_clipz.yml
    GET  /api/github/runs          ?workflow=sk_clipz.yml&limit=5
    GET  /api/github/runs/<id>
    GET  /api/github/runs/<id>/errors
    GET  /api/github/status
    GET  /api/github/workflows
    POST /api/github/trigger       {"workflow": "sk_clipz.yml", "ref": "main", "inputs": {}}
    POST /api/opencode/delegate    {"task": "...", "repo": "auto-shorts-clipper"}
    GET  /api/scheduler

The `www/` directory is served read-only at `/`; nothing in it is modified.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
import threading
import traceback
import urllib.parse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:  # package import
    from .config import CONFIG
    from .db import Database
    from .llm_brain import BrainUnavailable, JarvisBrain, TOOL_SCHEMAS
    from . import integrations
except ImportError:  # direct script
    from config import CONFIG  # type: ignore
    from db import Database  # type: ignore
    from llm_brain import BrainUnavailable, JarvisBrain, TOOL_SCHEMAS  # type: ignore
    import integrations  # type: ignore


APP_VERSION = "2.0"


# ---------------------------------------------------------------------------
# Briefing
# ---------------------------------------------------------------------------
def _now_local() -> datetime:
    tz = CONFIG.timezone
    return datetime.now(tz) if tz else datetime.now().astimezone()


def _plain_for_speech(text: str) -> str:
    text = re.sub(r"[*_`#>]+", "", text or "")
    text = re.sub(r"\n\s*[-•]\s*", ". ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _bullet(text: str) -> str:
    return "• " + re.sub(r"\s+", " ", text).strip()


def compile_briefing(store: Database) -> Tuple[str, Dict[str, Any]]:
    """Build a deterministic, TTS-friendly morning briefing."""
    now = _now_local()
    day = now.date().isoformat()
    lines: List[str] = [
        f"J.A.R.V.I.S. MORNING BRIEFING — {now.strftime('%A, %d %B %Y')}",
        "",
        "Good morning, sir. Your overnight report, minus the parts that can wait.",
        "",
        "AI & technology",
    ]
    meta: Dict[str, Any] = {"date": day, "news": 0, "tasks": 0, "github": False}

    try:
        news = integrations.google_search(CONFIG.briefing_news_query, 6)
    except Exception as exc:  # noqa: BLE001
        news = {"ok": False, "error": str(exc)}
    if news.get("ok"):
        if news.get("answer"):
            answer = re.sub(r"\s+", " ", str(news["answer"])).strip()
            lines.append(answer[:1800])
        items = news.get("items") or []
        for item in items[:6]:
            title = item.get("title") or ""
            source = item.get("source") or ""
            suffix = f" ({source})" if source else ""
            if title:
                lines.append(_bullet(f"{title}{suffix}"))
        meta["news"] = len(items) or (1 if news.get("answer") else 0)
        if not items and not news.get("answer"):
            lines.append("The wire is quiet; no fresh items survived the filters.")
    else:
        lines.append("The news wire is unavailable this morning. Cause: " + str(news.get("error") or news.get("detail") or "unknown")[:300])

    lines.extend(["", "Auto-shorts-clipper"])
    try:
        status = integrations.auto_shorts_status()
    except Exception as exc:  # noqa: BLE001
        status = {"ok": False, "error": str(exc)}
    if status.get("ok"):
        run = status.get("run") or {}
        lines.append(
            _bullet(
                f"Latest {status.get('workflow')} run #{run.get('run_number', '?')}: "
                f"{run.get('status', 'unknown')}/{run.get('conclusion') or 'in progress'} "
                f"on {run.get('branch') or 'main'}"
                + (f" — {run.get('url')}" if run.get("url") else "")
            )
        )
        recent_ids = status.get("recent_video_ids") or []
        if recent_ids:
            lines.append(_bullet("Recent uploaded video ids: " + ", ".join(str(x) for x in recent_ids[-5:])))
        elif status.get("posted_count") is not None:
            lines.append(_bullet(f"Upload ledger holds {status.get('posted_count')} entries."))
        else:
            lines.append(_bullet("No upload ledger was available from posted.json."))
        if run.get("status") == "completed" and run.get("conclusion") not in (None, "success"):
            lines.append(_bullet(f"The last run ended {run.get('conclusion')}; ask me to summarise the errors."))
        meta["github"] = True
    else:
        lines.append(_bullet("GitHub is not reporting this morning. " + str(status.get("error") or "")[:240]))

    lines.extend(["", "Study desk"])
    tasks = store.due_study_tasks(day, limit=8)
    if not tasks:
        open_tasks = [t for t in store.list_study_tasks() if not t.get("due_date")][:5]
        if open_tasks:
            lines.append("Nothing is due today. These remain on the desk:")
            tasks = open_tasks
        else:
            lines.append("No study tasks are due. The desk is unusually clear.")
    for task in tasks:
        due = task.get("due_date") or "no date"
        marker = "overdue" if task.get("due_date") and str(task["due_date"])[:10] < day else "due"
        notes = f" — {task['notes']}" if task.get("notes") else ""
        lines.append(_bullet(f"[{marker} {due}] {task.get('title')}{notes}"))
    meta["tasks"] = len(tasks)

    lines.extend(
        [
            "",
            "That is the shape of the day. I will keep the noise out of your way, sir.",
        ]
    )
    content = "\n".join(lines).strip() + "\n"
    return content, meta


class BriefingScheduler:
    """Compiles the briefing once a day and queues it for the next session."""

    def __init__(self, store: Database):
        self.store = store
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self.last_error: Optional[str] = None
        self.last_run: Optional[str] = None

    def start(self) -> None:
        if not CONFIG.briefing_enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="jarvis-briefing", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _target_minutes(self) -> int:
        return max(0, min(CONFIG.briefing_hour, 23)) * 60 + max(0, min(CONFIG.briefing_minute, 59))

    def _loop(self) -> None:
        # Small initial delay so the HTTP server binds first.
        self._stop.wait(2)
        while not self._stop.is_set():
            try:
                now = _now_local()
                today = now.date().isoformat()
                last_day = self.store.get_kv("briefing_last_date")
                minute_now = now.hour * 60 + now.minute
                if minute_now >= self._target_minutes() and last_day != today:
                    with self._lock:
                        last_day = self.store.get_kv("briefing_last_date")
                        if last_day != today:
                            content, meta = compile_briefing(self.store)
                            briefing_id = self.store.queue_briefing(
                                content,
                                scheduled_for=now.isoformat(timespec="seconds"),
                                meta=meta,
                            )
                            self.store.set_kv("briefing_last_date", today)
                            self.last_run = now.isoformat(timespec="seconds")
                            self.last_error = None
                            print(f"[briefing] queued #{briefing_id} for {today}", flush=True)
            except Exception as exc:  # noqa: BLE001 - scheduler must survive
                self.last_error = f"{type(exc).__name__}: {exc}"
                print(f"[briefing] error: {self.last_error}", file=sys.stderr, flush=True)
            self._stop.wait(max(10, CONFIG.scheduler_tick))

    def trigger(self) -> Dict[str, Any]:
        with self._lock:
            content, meta = compile_briefing(self.store)
            now = _now_local()
            briefing_id = self.store.queue_briefing(
                content,
                scheduled_for=now.isoformat(timespec="seconds"),
                meta=meta,
            )
            self.last_run = now.isoformat(timespec="seconds")
            self.last_error = None
            return {"ok": True, "id": briefing_id, "scheduled_for": self.last_run, "content": content, "meta": meta}

    def status(self) -> Dict[str, Any]:
        now = _now_local()
        target = now.replace(hour=CONFIG.briefing_hour, minute=CONFIG.briefing_minute, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return {
            "enabled": CONFIG.briefing_enabled,
            "running": bool(self._thread and self._thread.is_alive()),
            "timezone": CONFIG.timezone_name,
            "target": f"{CONFIG.briefing_hour:02d}:{CONFIG.briefing_minute:02d}",
            "next_run": target.isoformat(timespec="seconds"),
            "last_run": self.last_run,
            "last_date": self.store.get_kv("briefing_last_date"),
            "last_error": self.last_error,
        }


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------
class JarvisHandler(BaseHTTPRequestHandler):
    server_version = "JarvisHTTP/" + APP_VERSION
    protocol_version = "HTTP/1.1"

    brain: JarvisBrain
    store: Database
    scheduler: BriefingScheduler
    static_dir: Path

    # ---- plumbing ---------------------------------------------------------
    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[http] {self.address_string()} {fmt % args}", flush=True)

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

    def _json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, status: int, message: str, **extra: Any) -> None:
        self._json({"ok": False, "error": message, **extra}, status=status)

    def _read_json(self, limit: int = 2_000_000) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > limit:
            raise ValueError("request body too large")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except ValueError as exc:
            raise ValueError(f"invalid JSON body: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _authorized(self, query: Dict[str, List[str]]) -> bool:
        if not CONFIG.api_token:
            return True
        header = self.headers.get("Authorization") or ""
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not token:
            token = (query.get("token") or [""])[0]
        return token == CONFIG.api_token

    def _serve_static(self, path: str) -> None:
        rel = path.lstrip("/") or "index.html"
        if rel == "":
            rel = "index.html"
        candidate = (self.static_dir / rel).resolve()
        try:
            candidate.relative_to(self.static_dir.resolve())
        except ValueError:
            self._error(403, "forbidden")
            return
        if candidate.is_dir():
            candidate = candidate / "index.html"
        if not candidate.is_file():
            self._error(404, "not found")
            return
        data = candidate.read_bytes()
        mime, _ = mimetypes.guess_type(str(candidate))
        self.send_response(200)
        self.send_header("Content-Type", (mime or "application/octet-stream") + ("; charset=utf-8" if (mime or "").startswith("text/") or mime == "application/javascript" else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self._cors()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    # ---- verbs ------------------------------------------------------------
    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = urllib.parse.parse_qs(parsed.query)
        if not path.startswith("/api/") and path not in {"/health"}:
            self._serve_static(path)
            return
        if not self._authorized(query):
            self._error(401, "unauthorized")
            return
        try:
            self._route_get(path, query)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._error(500, f"{type(exc).__name__}: {exc}")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = urllib.parse.parse_qs(parsed.query)
        if not self._authorized(query):
            self._error(401, "unauthorized")
            return
        try:
            body = self._read_json()
            self._route_post(path, query, body)
        except ValueError as exc:
            self._error(400, str(exc))
        except BrainUnavailable as exc:
            self._error(503, "All LLM providers failed", details=exc.args[0] if exc.args else str(exc))
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._error(500, f"{type(exc).__name__}: {exc}")

    # ---- routing ----------------------------------------------------------
    def _route_get(self, path: str, query: Dict[str, List[str]]) -> None:
        store = self.store
        if path == "/health":
            self._json(
                {
                    "ok": True,
                    "app": "J.A.R.V.I.S.",
                    "version": APP_VERSION,
                    "time": _now_local().isoformat(timespec="seconds"),
                    "providers": self.brain.provider_status(),
                    "tools": [t["function"]["name"] for t in TOOL_SCHEMAS],
                    "scheduler": self.scheduler.status(),
                    "github": {
                        "repo": CONFIG.github_repo,
                        "workflow": CONFIG.github_workflow,
                    },
                    "integrations": integrations.tool_health(),
                    "db": str(CONFIG.db_path),
                }
            )
            return
        if path == "/api/briefing/latest":
            latest = store.latest_briefing()
            self._json({"ok": True, "briefing": latest})
            return
        if path == "/api/briefing/pending":
            consume = _flag(query, "consume", False)
            pending = store.pending_briefing(mark_delivered=consume)
            self._json({"ok": True, "has_briefing": bool(pending), "briefing": pending})
            return
        if path == "/api/tts/pending":
            consume = _flag(query, "consume", True)
            pending = store.pending_briefing(mark_delivered=consume)
            self._json(
                {
                    "ok": True,
                    "has_briefing": bool(pending),
                    "id": pending.get("id") if pending else None,
                    "text": pending.get("content") if pending else "",
                    "speech": _plain_for_speech(pending.get("content") or "") if pending else "",
                    "created_at": pending.get("created_at") if pending else None,
                    "consumed": consume,
                }
            )
            return
        if path == "/api/scheduler":
            self._json({"ok": True, **self.scheduler.status()})
            return
        if path == "/api/study/tasks":
            include_done = _flag(query, "include_done", False)
            tasks = store.list_study_tasks(include_done=include_done)
            self._json({"ok": True, "count": len(tasks), "tasks": tasks})
            return
        if path == "/api/github/latest":
            workflow = _q(query, "workflow")
            self._json(integrations.github_latest_run(workflow=workflow, repo=_q(query, "repo")))
            return
        if path == "/api/github/runs":
            workflow = _q(query, "workflow")
            limit = int(_q(query, "limit", "5") or 5)
            self._json(
                integrations.github_recent_runs(workflow=workflow, repo=_q(query, "repo"), limit=limit)
            )
            return
        if path == "/api/github/workflows":
            self._json(integrations.github_list_workflows(repo=_q(query, "repo")))
            return
        if path == "/api/github/status":
            self._json(
                integrations.auto_shorts_status(
                    repo=_q(query, "repo"), workflow=_q(query, "workflow")
                )
            )
            return
        match = re.fullmatch(r"/api/github/runs/(\d+)(/errors)?", path)
        if match:
            run_id = int(match.group(1))
            if match.group(2):
                self._json(integrations.github_summarize_run_errors(run_id=run_id, repo=_q(query, "repo")))
            else:
                self._json(integrations.github_run_status(run_id=run_id, repo=_q(query, "repo")))
            return
        self._error(404, f"unknown endpoint: {path}")

    def _route_post(self, path: str, query: Dict[str, List[str]], body: Dict[str, Any]) -> None:
        store = self.store
        if path in ("/api/chat", "/chat"):
            message = str(body.get("message", "")).strip()
            if not message:
                self._error(400, "message is required")
                return
            session_id = str(body.get("session_id") or "default")[:120]
            history = body.get("history")
            if not isinstance(history, list):
                history = store.get_history(session_id, limit=int(body.get("history_limit") or 20))
            pending = store.pending_briefing(mark_delivered=False)
            extra_context = str(body.get("context") or "")
            if pending:
                extra_context = (
                    "A MORNING BRIEFING IS QUEUED FOR THIS SESSION. Deliver it first, naturally and "
                    "briefly, then answer the user's message. Do not read it like a list unless asked.\n\n"
                    + str(pending.get("content") or "")
                    + ("\n\n" + extra_context if extra_context else "")
                )
            try:
                result = self.brain.chat(
                    message,
                    session_id=session_id,
                    history=history,
                    extra_context=extra_context,
                    max_steps=int(body.get("max_steps") or 8),
                )
            except BrainUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001
                self._error(500, f"{type(exc).__name__}: {exc}")
                return
            store.save_message(session_id, "user", message)
            store.save_message(session_id, "assistant", result.reply)
            if pending:
                store.mark_briefing_delivered(int(pending["id"]))
            payload = result.as_dict()
            payload.update(
                {
                    "ok": True,
                    "session_id": session_id,
                    "briefing_delivered": bool(pending),
                    "briefing_id": pending.get("id") if pending else None,
                }
            )
            self._json(payload)
            return
        if path == "/api/briefing/generate":
            self._json(self.scheduler.trigger())
            return
        if path == "/api/briefing/consume":
            pending = store.pending_briefing(mark_delivered=True)
            self._json(
                {
                    "ok": True,
                    "has_briefing": bool(pending),
                    "briefing": pending,
                    "speech": _plain_for_speech((pending or {}).get("content") or ""),
                }
            )
            return
        if path == "/api/study/tasks":
            title = str(body.get("title", "")).strip()
            if not title:
                self._error(400, "title is required")
                return
            due = body.get("due_date") or None
            if due:
                try:
                    datetime.strptime(str(due), "%Y-%m-%d")
                except ValueError:
                    self._error(400, "due_date must be YYYY-MM-DD")
                    return
            task_id = store.add_study_task(title, due_date=due, notes=body.get("notes") or None)
            self._json({"ok": True, "task_id": task_id, "message": "Study task added."}, status=201)
            return
        match = re.fullmatch(r"/api/study/tasks/(\d+)/complete", path)
        if match:
            task_id = int(match.group(1))
            ok = store.complete_study_task(task_id)
            self._json(
                {
                    "ok": ok,
                    "task_id": task_id,
                    "message": "Task marked complete." if ok else "Open task not found.",
                },
                status=200 if ok else 404,
            )
            return
        if path == "/api/github/trigger":
            self._json(
                integrations.github_trigger_workflow(
                    workflow=body.get("workflow") or None,
                    ref=body.get("ref") or None,
                    inputs=body.get("inputs") if isinstance(body.get("inputs"), dict) else None,
                    repo=body.get("repo") or None,
                )
            )
            return
        if path == "/api/opencode/delegate":
            task = str(body.get("task", "")).strip()
            repo = str(body.get("repo") or body.get("repo_path") or "").strip()
            if not task or not repo:
                self._error(400, "task and repo are required")
                return
            self._json(
                integrations.delegate_to_opencode(
                    task=task,
                    repo=repo,
                    timeout=int(body.get("timeout") or 0),
                    model=str(body.get("model") or ""),
                    agent=str(body.get("agent") or ""),
                )
            )
            return
        self._error(404, f"unknown endpoint: {path}")


def _q(query: Dict[str, List[str]], key: str, default: Optional[str] = None) -> Optional[str]:
    values = query.get(key)
    return values[0] if values else default


def _flag(query: Dict[str, List[str]], key: str, default: bool = False) -> bool:
    values = query.get(key)
    if not values:
        return default
    return values[0].strip().lower() in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def build_server(host: Optional[str] = None, port: Optional[int] = None,
                 with_scheduler: bool = True) -> ThreadingHTTPServer:
    store = Database(CONFIG.db_path)
    brain = JarvisBrain(store)
    scheduler = BriefingScheduler(store)
    if with_scheduler:
        scheduler.start()

    class Handler(JarvisHandler):
        pass

    Handler.brain = brain
    Handler.store = store
    Handler.scheduler = scheduler
    Handler.static_dir = CONFIG.www_dir

    server = ThreadingHTTPServer((host or CONFIG.host, int(port or CONFIG.port)), Handler)
    server.daemon_threads = True
    return server


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="J.A.R.V.I.S. backend")
    parser.add_argument("--host", default=CONFIG.host)
    parser.add_argument("--port", type=int, default=CONFIG.port)
    parser.add_argument("--no-scheduler", action="store_true")
    parser.add_argument("--briefing-now", action="store_true",
                        help="compile and queue one briefing, then exit")
    args = parser.parse_args(argv)

    if args.briefing_now:
        store = Database(CONFIG.db_path)
        scheduler = BriefingScheduler(store)
        result = scheduler.trigger()
        print(result.get("content") or "")
        print(f"[briefing] queued #{result.get('id')}", flush=True)
        return 0

    server = build_server(args.host, args.port, with_scheduler=not args.no_scheduler)
    configured = [name for name, st in JarvisBrain(Database(CONFIG.db_path)).provider_status().items() if st["configured"]]
    print(f"J.A.R.V.I.S. {APP_VERSION} listening on http://{args.host}:{args.port}", flush=True)
    print(f"Providers: {', '.join(configured) or 'none configured (Ollama may still be local)'}", flush=True)
    print(f"Serving UI from {CONFIG.www_dir}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
