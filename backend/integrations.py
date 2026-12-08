"""External integrations used as J.A.R.V.I.S. tools.

Standard library only (urllib, sqlite3, subprocess).  Every function returns a
JSON-serialisable dict and never raises for expected remote failures; the
brain gets a readable error it can report honestly.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

try:  # package import
    from . import config
except ImportError:  # direct execution
    import config  # type: ignore

USER_AGENT = "Jarvis-Backend/2.0 (+https://github.com/itsandeepbro)"
_SECRET_RE = re.compile(
    r"(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{16,}|"
    r"AIza[0-9A-Za-z_-]{20,}|Bearer\s+[A-Za-z0-9._-]{10,})"
)


def redact(text: str) -> str:
    return _SECRET_RE.sub("[redacted]", text or "")


def _http(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    data: Optional[bytes] = None,
    timeout: float = 30.0,
    max_bytes: int = 8_000_000,
) -> Tuple[int, Dict[str, str], bytes]:
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", USER_AGENT)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(max_bytes)
            return resp.status, dict(resp.headers), body
    except urllib.error.HTTPError as exc:
        body = exc.read(max_bytes) if exc.fp else b""
        return exc.code, dict(exc.headers or {}), body
    except Exception as exc:  # URLError, timeout, ssl ...
        raise ConnectionError(f"{type(exc).__name__}: {exc}") from exc


def _json_or_text(body: bytes) -> Any:
    text = body.decode("utf-8", "replace")
    try:
        return json.loads(text)
    except ValueError:
        return text


# ---------------------------------------------------------------------------
# Google News / web search
# ---------------------------------------------------------------------------
def _strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()


def _google_news_rss(query: str, max_results: int) -> List[Dict[str, str]]:
    url = (
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote(query)
        + "&hl=en-IN&gl=IN&ceid=IN:en"
    )
    status, _, body = _http(url, timeout=20)
    if status != 200:
        raise ConnectionError(f"Google News RSS returned HTTP {status}")
    root = ET.fromstring(body)
    items: List[Dict[str, str]] = []
    for node in root.findall(".//item")[:max_results]:
        title = _strip_html(node.findtext("title") or "")
        link = (node.findtext("link") or "").strip()
        pub = (node.findtext("pubDate") or "").strip()
        source = ""
        src_node = node.find("source")
        if src_node is not None:
            source = _strip_html(src_node.text or "")
        if title:
            items.append({"title": title, "url": link, "source": source, "published": pub})
    return items


def _duckduckgo(query: str, max_results: int) -> List[Dict[str, str]]:
    url = "https://api.duckduckgo.com/?" + urllib.parse.urlencode(
        {"q": query, "format": "json", "no_html": 1, "skip_disambig": 1}
    )
    status, _, body = _http(url, timeout=20)
    if status != 200:
        return []
    payload = _json_or_text(body)
    if not isinstance(payload, dict):
        return []
    items: List[Dict[str, str]] = []
    abstract = payload.get("AbstractText")
    if abstract:
        items.append(
            {
                "title": payload.get("Heading") or query,
                "snippet": abstract,
                "url": payload.get("AbstractURL") or "",
                "source": payload.get("AbstractSource") or "DuckDuckGo",
            }
        )
    for topic in payload.get("RelatedTopics", []) or []:
        if len(items) >= max_results:
            break
        if isinstance(topic, dict) and topic.get("Text"):
            items.append(
                {
                    "title": topic.get("Text", "")[:120],
                    "snippet": topic.get("Text", ""),
                    "url": topic.get("FirstURL", ""),
                    "source": "DuckDuckGo",
                }
            )
    return items[:max_results]


def _gemini_grounded_search(query: str, max_results: int) -> Optional[Dict[str, Any]]:
    """Use Gemini's real Google Search grounding when a key is available."""
    key = config.CONFIG.gemini_api_key
    if not key:
        return None
    model = config.CONFIG.gemini_model
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + urllib.parse.quote(model)
        + ":generateContent"
    )
    prompt = (
        f"Search the web for: {query}\n"
        f"Return the {max_results} most relevant, recent items. For each give a "
        "one-line factual summary and the source name. Be concise; no preamble."
    )
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "tools": [{"googleSearch": {}}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1400},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": key, "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read(2_000_000).decode("utf-8", "replace"))
    except Exception:
        return None
    candidates = data.get("candidates") or []
    if not candidates:
        return None
    parts = (candidates[0].get("content") or {}).get("parts") or []
    answer = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
    sources: List[Dict[str, str]] = []
    meta = candidates[0].get("groundingMetadata") or {}
    for chunk in meta.get("groundingChunks", []) or []:
        web = chunk.get("web") or {}
        if web.get("uri"):
            sources.append({"title": web.get("title", ""), "url": web.get("uri", "")})
    if not answer and not sources:
        return None
    return {"query": query, "answer": answer, "sources": sources[:max_results], "provider": "google"}


def google_search(query: str, max_results: int = 6) -> Dict[str, Any]:
    """Search the web.  Prefers Gemini Google Search grounding, then RSS/DDG."""
    query = (query or "").strip()
    if not query:
        return {"ok": False, "error": "query is required"}
    max_results = max(1, min(int(max_results or 6), 10))
    grounded = _gemini_grounded_search(query, max_results)
    if grounded:
        return {"ok": True, **grounded}
    errors: List[str] = []
    try:
        items = _google_news_rss(query, max_results)
        if items:
            return {"ok": True, "query": query, "items": items, "provider": "google_news_rss"}
    except Exception as exc:
        errors.append(redact(str(exc)))
    try:
        items = _duckduckgo(query, max_results)
        if items:
            return {"ok": True, "query": query, "items": items, "provider": "duckduckgo"}
    except Exception as exc:
        errors.append(redact(str(exc)))
    return {
        "ok": False,
        "error": "web search unavailable",
        "detail": "; ".join(errors) or "no results",
    }


# ---------------------------------------------------------------------------
# GitHub Actions
# ---------------------------------------------------------------------------
class GitHubError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def _gh_token() -> Optional[str]:
    if config.CONFIG.github_token:
        return config.CONFIG.github_token
    # gh CLI is often already logged in on a dev phone.
    gh = shutil.which("gh")
    if gh:
        try:
            out = subprocess.run(
                [gh, "auth", "token"], capture_output=True, text=True, timeout=10
            )
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout.strip()
        except Exception:
            pass
    hosts = Path.home() / ".config" / "gh" / "hosts.yml"
    if hosts.is_file():
        try:
            text = hosts.read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                if "oauth_token:" in line:
                    return line.split("oauth_token:", 1)[1].strip().strip('"').strip("'")
        except OSError:
            pass
    return None


def _github(method: str, path: str, payload: Optional[Dict[str, Any]] = None,
            accept: str = "application/vnd.github+json", raw: bool = False) -> Any:
    token = _gh_token()
    headers = {
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    url = path if path.startswith("http") else config.CONFIG.github_api + path
    status, resp_headers, body = _http(url, method=method, headers=headers, data=data, timeout=45)
    if status >= 400:
        detail = redact(body.decode("utf-8", "replace"))[:400]
        hint = ""
        if status in (401, 403):
            hint = " (GitHub token missing/expired or lacks workflow scope)"
        raise GitHubError(f"GitHub API HTTP {status}{hint}: {detail}", status)
    if raw:
        return body, resp_headers
    return _json_or_text(body) if body else None


def _repo(repo: Optional[str]) -> str:
    return (repo or config.CONFIG.github_repo).strip()


def _run_brief(run: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": run.get("id"),
        "run_number": run.get("run_number"),
        "workflow": run.get("name") or run.get("workflow_name") or "",
        "status": run.get("status"),
        "conclusion": run.get("conclusion"),
        "event": run.get("event"),
        "branch": run.get("head_branch"),
        "sha": (run.get("head_sha") or "")[:12],
        "created_at": run.get("created_at"),
        "updated_at": run.get("updated_at"),
        "url": run.get("html_url"),
        "attempt": run.get("run_attempt"),
    }


def github_latest_run(workflow: Optional[str] = None, repo: Optional[str] = None) -> Dict[str, Any]:
    repo = _repo(repo)
    workflow = (workflow or config.CONFIG.github_workflow).strip()
    try:
        if workflow:
            path = f"/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow)}/runs?per_page=1"
        else:
            path = f"/repos/{repo}/actions/runs?per_page=1"
        data = _github("GET", path)
        runs = (data or {}).get("workflow_runs") or []
        if not runs:
            return {"ok": False, "repo": repo, "workflow": workflow, "error": "no workflow runs found"}
        run = _run_brief(runs[0])
        return {"ok": True, "repo": repo, "workflow": workflow, "run": run}
    except Exception as exc:
        return {"ok": False, "repo": repo, "workflow": workflow, "error": redact(str(exc))}


def github_recent_runs(workflow: Optional[str] = None, repo: Optional[str] = None,
                       limit: int = 5) -> Dict[str, Any]:
    repo = _repo(repo)
    workflow = (workflow or config.CONFIG.github_workflow).strip()
    limit = max(1, min(int(limit or 5), 10))
    try:
        path = (
            f"/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow)}/runs?per_page={limit}"
            if workflow
            else f"/repos/{repo}/actions/runs?per_page={limit}"
        )
        data = _github("GET", path)
        runs = [_run_brief(r) for r in ((data or {}).get("workflow_runs") or [])]
        return {"ok": True, "repo": repo, "workflow": workflow, "runs": runs}
    except Exception as exc:
        return {"ok": False, "repo": repo, "workflow": workflow, "error": redact(str(exc))}


def github_list_workflows(repo: Optional[str] = None) -> Dict[str, Any]:
    repo = _repo(repo)
    try:
        data = _github("GET", f"/repos/{repo}/actions/workflows?per_page=50")
        workflows = [
            {
                "id": w.get("id"),
                "name": w.get("name"),
                "file": (w.get("path") or "").split("/")[-1],
                "path": w.get("path"),
                "state": w.get("state"),
            }
            for w in ((data or {}).get("workflows") or [])
        ]
        return {"ok": True, "repo": repo, "workflows": workflows}
    except Exception as exc:
        return {"ok": False, "repo": repo, "error": redact(str(exc))}


def github_run_status(run_id: Optional[int] = None, repo: Optional[str] = None) -> Dict[str, Any]:
    repo = _repo(repo)
    try:
        if run_id is None:
            latest = github_latest_run(repo=repo)
            if not latest.get("ok"):
                return latest
            run_id = latest["run"]["id"]
        run = _github("GET", f"/repos/{repo}/actions/runs/{int(run_id)}")
        jobs_payload = _github("GET", f"/repos/{repo}/actions/runs/{int(run_id)}/jobs?per_page=30")
        jobs = []
        for job in (jobs_payload or {}).get("jobs", []) or []:
            jobs.append(
                {
                    "name": job.get("name"),
                    "status": job.get("status"),
                    "conclusion": job.get("conclusion"),
                    "started_at": job.get("started_at"),
                    "completed_at": job.get("completed_at"),
                    "steps": [
                        {"name": s.get("name"), "conclusion": s.get("conclusion"),
                         "number": s.get("number")}
                        for s in (job.get("steps") or [])
                    ],
                }
            )
        return {"ok": True, "repo": repo, "run": _run_brief(run or {}), "jobs": jobs}
    except Exception as exc:
        return {"ok": False, "repo": repo, "run_id": run_id, "error": redact(str(exc))}


def github_trigger_workflow(
    workflow: Optional[str] = None,
    ref: Optional[str] = None,
    inputs: Optional[Dict[str, Any]] = None,
    repo: Optional[str] = None,
) -> Dict[str, Any]:
    repo = _repo(repo)
    workflow = (workflow or config.CONFIG.github_workflow).strip()
    ref = (ref or "main").strip()
    try:
        path = f"/repos/{repo}/actions/workflows/{urllib.parse.quote(workflow)}/dispatches"
        _github("POST", path, {"ref": ref, "inputs": inputs or {}})
        latest = github_latest_run(workflow=workflow, repo=repo)
        return {
            "ok": True,
            "repo": repo,
            "workflow": workflow,
            "ref": ref,
            "inputs": inputs or {},
            "message": f"Dispatch accepted for {workflow} on {ref}.",
            "latest_run": latest.get("run") if latest.get("ok") else None,
        }
    except Exception as exc:
        return {"ok": False, "repo": repo, "workflow": workflow, "error": redact(str(exc))}


def _download_run_logs(run_id: int, repo: str) -> Optional[str]:
    # Prefer gh: it handles auth/redirects and failed-log filtering for us.
    gh = shutil.which("gh")
    if gh:
        try:
            out = subprocess.run(
                [gh, "run", "view", str(int(run_id)), "--repo", repo, "--log-failed"],
                capture_output=True,
                text=True,
                timeout=90,
            )
            text = (out.stdout or "") + (out.stderr or "")
            if out.returncode == 0 and text.strip():
                return text
        except Exception:
            pass
    try:
        body, headers = _github(
            "GET",
            f"/repos/{repo}/actions/runs/{int(run_id)}/logs",
            accept="application/vnd.github+json",
            raw=True,
        )
        content_type = (headers.get("Content-Type") or "").lower()
        if "zip" in content_type or body[:2] == b"PK":
            chunks: List[str] = []
            with zipfile.ZipFile(io.BytesIO(body)) as archive:
                for name in archive.namelist():
                    if name.lower().endswith((".txt", ".log")):
                        try:
                            chunks.append(f"\n===== {name} =====\n")
                            chunks.append(archive.read(name).decode("utf-8", "replace"))
                        except Exception:
                            continue
            return "".join(chunks)
        return body.decode("utf-8", "replace")
    except Exception:
        return None


_ERROR_PATTERNS = re.compile(
    r"(##\[error\]|\berror\b|\bfailed\b|\bfailure\b|traceback|exception|fatal|"
    r"permission denied|not found|exit code [1-9]|quota|rate limit|unauthorized|"
    r"keyerror|valueerror|typeerror|modulenotfounderror)",
    re.IGNORECASE,
)


def summarize_error_lines(raw: str, max_lines: int = 40) -> List[str]:
    if not raw:
        return []
    # Strip ANSI and GitHub timestamps, keep the meaningful text.
    clean = re.sub(r"\x1b\[[0-9;]*m", "", raw)
    seen = set()
    picked: List[str] = []
    for line in clean.splitlines():
        line = line.strip()
        if not line:
            continue
        line = re.sub(r"^\d{4}-\d{2}-\d{2}T[0-9:.]+Z\s*", "", line)
        if len(line) > 500:
            line = line[:500] + "..."
        if not _ERROR_PATTERNS.search(line):
            continue
        key = re.sub(r"\s+", " ", line.lower())
        if key in seen:
            continue
        seen.add(key)
        picked.append(redact(line))
        if len(picked) >= max_lines:
            break
    return picked


def github_summarize_run_errors(run_id: Optional[int] = None, repo: Optional[str] = None) -> Dict[str, Any]:
    repo = _repo(repo)
    status = github_run_status(run_id=run_id, repo=repo)
    if not status.get("ok"):
        return status
    run = status["run"]
    jobs = status.get("jobs") or []
    failed_jobs = [j for j in jobs if (j.get("conclusion") or "").lower() == "failure"]
    failed_steps = [
        {"job": j.get("name"), "step": s.get("name"), "number": s.get("number")}
        for j in jobs
        for s in (j.get("steps") or [])
        if (s.get("conclusion") or "").lower() == "failure"
    ]
    raw = _download_run_logs(int(run["id"]), repo)
    lines = summarize_error_lines(raw or "")
    if (run.get("conclusion") or "") == "success":
        lines = []
    if run.get("status") != "completed":
        verdict = f"Run #{run.get('run_number')} is still {run.get('status')}."
    elif (run.get("conclusion") or "") == "success":
        verdict = f"Run #{run.get('run_number')} succeeded; no errors to report."
    elif lines:
        verdict = f"Run #{run.get('run_number')} {run.get('conclusion')}: {len(lines)} error lines found."
    elif failed_steps:
        names = ", ".join(f"{s['job']} / {s['step']}" for s in failed_steps[:5])
        verdict = f"Run #{run.get('run_number')} {run.get('conclusion')}; failed steps: {names}."
    else:
        verdict = (
            f"Run #{run.get('run_number')} {run.get('conclusion')}; logs were not available, "
            "inspect the run page."
        )
    return {
        "ok": True,
        "repo": repo,
        "run": run,
        "failed_jobs": [j.get("name") for j in failed_jobs],
        "failed_steps": failed_steps[:20],
        "errors": lines,
        "summary": verdict,
        "url": run.get("url"),
    }


# ---------------------------------------------------------------------------
# Auto-shorts-clipper combined status
# ---------------------------------------------------------------------------
def auto_shorts_status(repo: Optional[str] = None, workflow: Optional[str] = None) -> Dict[str, Any]:
    """Latest workflow state plus the repository's posted.json upload ledger."""
    repo = _repo(repo)
    latest = github_latest_run(workflow=workflow, repo=repo)
    recent = github_recent_runs(workflow=workflow, repo=repo, limit=5)
    posted: Any = None
    try:
        body, _ = _github(
            "GET",
            f"https://raw.githubusercontent.com/{repo}/main/posted.json",
            accept="text/plain",
            raw=True,
        )
        posted = _json_or_text(body)
    except Exception:
        posted = None

    run = latest.get("run") if latest.get("ok") else None
    if not run:
        summary = "No workflow run data available."
    elif run.get("status") != "completed":
        summary = f"Run #{run.get('run_number')} is {run.get('status')}."
    elif run.get("conclusion") == "success":
        summary = f"Run #{run.get('run_number')} succeeded at {run.get('updated_at')}."
    else:
        summary = f"Run #{run.get('run_number')} finished {run.get('conclusion')}."

    posted_ids: List[Any] = []
    if isinstance(posted, list):
        posted_ids = posted[-5:]
    elif isinstance(posted, dict):
        for key in ("posted", "videos", "uploads", "video_ids"):
            if isinstance(posted.get(key), list):
                posted_ids = posted[key][-5:]
                break
        if not posted_ids:
            posted_ids = list(posted.keys())[-5:]

    return {
        "ok": bool(run),
        "repo": repo,
        "workflow": workflow or config.CONFIG.github_workflow,
        "run": run,
        "summary": summary,
        "recent_runs": recent.get("runs", []),
        "posted_count": len(posted) if isinstance(posted, list) else None,
        "recent_video_ids": posted_ids,
    }


# ---------------------------------------------------------------------------
# OpenCode delegation
# ---------------------------------------------------------------------------
def _git_output(repo: Path, *args: str, timeout: int = 20) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return (proc.stdout or "").strip()
    except Exception:
        return ""


def _inside_roots(path: Path) -> bool:
    resolved = path.resolve()
    for root in config.CONFIG.workspace_roots:
        try:
            resolved.relative_to(root.resolve())
            return True
        except ValueError:
            continue
    return False


def resolve_repo(repo: str) -> Path:
    raw = (repo or "").strip()
    if not raw:
        raise ValueError("repo is required")
    expanded = Path(os.path.expanduser(raw))
    candidates: List[Path] = []
    if expanded.is_absolute():
        candidates.append(expanded)
    else:
        for root in config.CONFIG.workspace_roots:
            candidates.append(root / raw)
        # Allow a bare repo name that lives one level down.
        if "/" not in raw:
            for root in config.CONFIG.workspace_roots:
                try:
                    candidates.extend(p for p in root.glob(f"*/{raw}") if p.is_dir())
                except OSError:
                    pass
    for candidate in candidates:
        if candidate.is_dir():
            resolved = candidate.resolve()
            if not _inside_roots(resolved):
                raise ValueError(
                    "repo must live under JARVIS_WORKSPACES: "
                    + ", ".join(str(p) for p in config.CONFIG.workspace_roots)
                )
            return resolved
    raise FileNotFoundError(
        "repo folder not found. Tried: "
        + ", ".join(str(c) for c in candidates[:8])
        + ". Set JARVIS_WORKSPACES if it lives elsewhere."
    )


def _extract_opencode_text(stdout: str) -> str:
    """Best-effort extraction of assistant text from `opencode run --format json`."""
    chunks: List[str] = []
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            chunks.append(line)
            continue
        if not isinstance(event, dict):
            continue
        part = event.get("part")
        if isinstance(part, dict) and part.get("type") == "text" and part.get("text"):
            chunks.append(str(part["text"]))
            continue
        props = event.get("properties")
        if isinstance(props, dict):
            part = props.get("part")
            if isinstance(part, dict) and part.get("type") == "text" and part.get("text"):
                chunks.append(str(part["text"]))
                continue
            if isinstance(props.get("text"), str):
                chunks.append(props["text"])
                continue
        if isinstance(event.get("text"), str):
            chunks.append(event["text"])
        message = event.get("message")
        if isinstance(message, dict):
            content = message.get("content")
            if isinstance(content, str):
                chunks.append(content)
            elif isinstance(content, list):
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
                        chunks.append(str(item["text"]))
    text = "\n".join(c for c in chunks if c.strip()).strip()
    return text


def delegate_to_opencode(
    task: str,
    repo: str,
    timeout: int = 0,
    model: str = "",
    agent: str = "",
) -> Dict[str, Any]:
    """Run a non-interactive OpenCode task inside a local repo and summarise it."""
    task = (task or "").strip()
    if not task:
        return {"ok": False, "error": "task is required"}
    try:
        repo_path = resolve_repo(repo)
    except Exception as exc:
        return {"ok": False, "error": redact(str(exc))}
    if not (repo_path / ".git").exists():
        return {"ok": False, "error": f"not a git repository: {repo_path}"}

    bin_path = config.CONFIG.opencode_bin
    if not (shutil.which(bin_path) or Path(bin_path).is_file()):
        return {"ok": False, "error": f"opencode executable not found: {bin_path}"}

    before_status = _git_output(repo_path, "status", "--porcelain")
    before_head = _git_output(repo_path, "rev-parse", "--short", "HEAD")
    cmd = [bin_path, "run", "--format", "json", "--title", f"jarvis-delegate-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"]
    if config.CONFIG.opencode_auto_approve:
        cmd.append("--auto")
    chosen_model = model or config.CONFIG.opencode_model
    if chosen_model:
        cmd.extend(["--model", chosen_model])
    chosen_agent = agent or config.CONFIG.opencode_agent
    if chosen_agent:
        cmd.extend(["--agent", chosen_agent])
    cmd.append(task)

    timeout_s = max(30, min(int(timeout or config.CONFIG.opencode_timeout), 3600))
    started = datetime.now(timezone.utc)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(repo_path),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        stdout, stderr, code = proc.stdout or "", proc.stderr or "", proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        code, timed_out = -1, True
    except Exception as exc:
        return {"ok": False, "error": redact(f"{type(exc).__name__}: {exc}")}

    elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    after_status = _git_output(repo_path, "status", "--porcelain")
    diff_stat = _git_output(repo_path, "diff", "--stat")
    after_head = _git_output(repo_path, "rev-parse", "--short", "HEAD")

    changed = []
    for line in after_status.splitlines():
        path = line[3:].strip() if len(line) > 3 else line.strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if path and path not in changed:
            changed.append(path)
    before_paths = set()
    for line in before_status.splitlines():
        path = line[3:].strip() if len(line) > 3 else line.strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        before_paths.add(path)
    new_changes = [p for p in changed if p not in before_paths]

    assistant_text = _extract_opencode_text(stdout)
    if not assistant_text and stderr.strip():
        assistant_text = stderr.strip()
    if timed_out:
        summary = f"Timed out after {timeout_s}s."
    elif code == 0:
        summary = assistant_text or "OpenCode finished without a text report."
    else:
        summary = f"OpenCode exited {code}. " + (assistant_text or stderr.strip() or "No output.")
    summary = redact(summary)
    if len(summary) > 2500:
        summary = summary[:2500] + "\n...[truncated]"

    lines = [f"Repo: {repo_path}", f"Exit: {code} in {elapsed:.0f}s"]
    if new_changes:
        lines.append("Changed files: " + ", ".join(new_changes[:15]))
    elif changed:
        lines.append("Working tree already dirty; no new paths changed.")
    else:
        lines.append("No file changes detected.")
    if diff_stat:
        lines.append("Diffstat:\n" + diff_stat[:1200])
    if before_head != after_head:
        lines.append(f"HEAD moved {before_head} -> {after_head}.")
    lines.append("Report:\n" + summary)

    return {
        "ok": code == 0 and not timed_out,
        "repo": str(repo_path),
        "exit_code": code,
        "timed_out": timed_out,
        "elapsed_seconds": round(elapsed, 1),
        "changed_files": new_changes or changed,
        "diff_stat": diff_stat,
        "head_before": before_head,
        "head_after": after_head,
        "summary": "\n".join(lines),
        "report": summary,
    }


def tool_health() -> Dict[str, Any]:
    """Small diagnostic used by /health: what is actually configured."""
    return {
        "github_repo": config.CONFIG.github_repo,
        "github_workflow": config.CONFIG.github_workflow,
        "github_token": "gh-cli-or-env" if _gh_token() else "missing",
        "google_search": "gemini-grounding" if config.CONFIG.gemini_api_key else "rss-fallback",
        "opencode": shutil.which(config.CONFIG.opencode_bin) or "missing",
        "workspace_roots": [str(p) for p in config.CONFIG.workspace_roots],
    }
