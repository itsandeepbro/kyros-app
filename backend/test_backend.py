"""Offline unit tests for the J.A.R.V.I.S. backend."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from . import config, integrations, llm_brain, server
from .db import Database


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Database(Path(self.tmp.name) / "test.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_study_task_lifecycle(self) -> None:
        task_id = self.store.add_study_task("Linear algebra", due_date="2026-12-08")
        tasks = self.store.list_study_tasks()
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["title"], "Linear algebra")
        self.assertTrue(self.store.complete_study_task(task_id))
        self.assertEqual(self.store.list_study_tasks(), [])
        self.assertEqual(len(self.store.list_study_tasks(include_done=True)), 1)

    def test_due_tasks_include_overdue(self) -> None:
        self.store.add_study_task("Overdue", due_date="2026-12-01")
        self.store.add_study_task("Today", due_date="2026-12-08")
        self.store.add_study_task("Later", due_date="2026-12-20")
        due = self.store.due_study_tasks("2026-12-08")
        self.assertEqual([t["title"] for t in due], ["Overdue", "Today"])

    def test_briefing_queue_and_consume(self) -> None:
        briefing_id = self.store.queue_briefing("Morning, sir.", meta={"date": "2026-12-08"})
        pending = self.store.pending_briefing(mark_delivered=False)
        self.assertEqual(pending["id"], briefing_id)
        self.assertEqual(self.store.pending_briefing(mark_delivered=False)["content"], "Morning, sir.")
        delivered = self.store.pending_briefing(mark_delivered=True)
        self.assertEqual(delivered["id"], briefing_id)
        self.assertIsNone(self.store.pending_briefing(mark_delivered=False))
        self.assertEqual(self.store.latest_briefing()["status"], "delivered")


class ToolTests(unittest.TestCase):
    def test_error_summary_keeps_real_lines(self) -> None:
        raw = """
2026-12-08T01:02:03Z ##[error]Process completed with exit code 1.
2026-12-08T01:02:04Z ##[error]Process completed with exit code 1.
2026-12-08T01:02:05Z Traceback (most recent call last):
2026-12-08T01:02:06Z ValueError: GEMINI_API_KEY missing
2026-12-08T01:02:07Z all good here
"""
        lines = integrations.summarize_error_lines(raw)
        self.assertTrue(any("exit code 1" in line for line in lines))
        self.assertTrue(any("ValueError" in line for line in lines))
        self.assertEqual(len(lines), 3, lines)

    def test_repo_resolution_is_confined(self) -> None:
        with tempfile.TemporaryDirectory(dir=config.PROJECT_ROOT) as tmp:
            repo = Path(tmp) / "demo-repo"
            repo.mkdir()
            (repo / ".git").mkdir()
            self.assertEqual(integrations.resolve_repo(str(repo)), repo.resolve())
        with self.assertRaises(ValueError):
            integrations.resolve_repo("/")

    def test_opencode_json_text_extraction(self) -> None:
        output = (
            '{"type":"message.part.updated","properties":{"part":{"type":"text","text":"First"}}}\n'
            '{"type":"text","text":"Second"}\n'
            "plain fallback line\n"
        )
        text = integrations._extract_opencode_text(output)
        self.assertIn("First", text)
        self.assertIn("Second", text)


class BriefingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Database(Path(self.tmp.name) / "brief.db")
        self._search = integrations.google_search
        self._status = integrations.auto_shorts_status

    def tearDown(self) -> None:
        integrations.google_search = self._search
        integrations.auto_shorts_status = self._status
        self.tmp.cleanup()

    def test_compiles_three_sections(self) -> None:
        integrations.google_search = lambda q, n=6: {
            "ok": True,
            "answer": "AI news line.",
            "sources": [{"title": "Source One", "url": "https://example.com"}],
            "items": [],
        }
        integrations.auto_shorts_status = lambda repo=None, workflow=None: {
            "ok": True,
            "workflow": "sk_clipz.yml",
            "run": {"run_number": 9, "status": "completed", "conclusion": "success",
                    "branch": "main", "url": "https://example.com/run"},
            "recent_video_ids": ["abc123"],
        }
        self.store.add_study_task("Revise calculus", due_date=server._now_local().date().isoformat())
        content, meta = server.compile_briefing(self.store)
        self.assertIn("AI & technology", content)
        self.assertIn("AUTO-SHORTS-CLIPPER", content.upper())
        self.assertIn("Revise calculus", content)
        self.assertTrue(meta["github"])
        self.assertEqual(meta["tasks"], 1)


class BrainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Database(Path(self.tmp.name) / "brain.db")
        self.brain = llm_brain.JarvisBrain(self.store)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_persona_and_step_cap(self) -> None:
        prompt = llm_brain.system_prompt()
        self.assertIn("J.A.R.V.I.S.", prompt)
        self.assertIn("dry-witted", prompt)
        self.assertIn("8 tool rounds", prompt)
        self.assertEqual(llm_brain.MAX_STEPS, 8)

    def test_tool_loop_executes_and_returns(self) -> None:
        responses = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "get_current_time", "arguments": "{}"},
                }],
                "_provider": "test", "_model": "test-model",
            },
            {
                "role": "assistant",
                "content": "It is midday, sir.",
                "tool_calls": [],
                "_provider": "test", "_model": "test-model",
            },
        ]
        self.brain._complete = lambda *a, **k: responses.pop(0)  # type: ignore[method-assign]
        result = self.brain.chat("What time is it?", history=[])
        self.assertEqual(result.reply, "It is midday, sir.")
        self.assertEqual(result.steps, 2)
        self.assertEqual(result.tool_trace[0]["tool"], "get_current_time")
        self.assertTrue(result.tool_trace[0]["ok"])

    def test_budget_exhaustion_forces_final_answer(self) -> None:
        calls = {"n": 0}

        def always_tool(*args, **kwargs):
            calls["n"] += 1
            if (len(args) >= 3 and args[2] is None) or kwargs.get("tools", "unset") is None:
                return {
                    "role": "assistant", "content": "Final answer, sir.",
                    "tool_calls": [], "_provider": "test", "_model": "test-model",
                }
            return {
                "role": "assistant", "content": "",
                "tool_calls": [{
                    "id": f"call-{calls['n']}", "type": "function",
                    "function": {"name": "get_current_time", "arguments": "{}"},
                }],
                "_provider": "test", "_model": "test-model",
            }

        self.brain._complete = always_tool  # type: ignore[method-assign]
        result = self.brain.chat("loop forever", history=[], max_steps=99)
        self.assertEqual(result.steps, 8)
        self.assertEqual(result.reply, "Final answer, sir.")

    def test_provider_failover_order(self) -> None:
        class FakeProvider:
            def __init__(self, name):
                self.name = name
                self.configured = True

        providers = [FakeProvider("gemini"), FakeProvider("openrouter"), FakeProvider("groq")]
        original_providers = llm_brain._providers
        original_call = llm_brain._call_provider
        llm_brain._providers = lambda: providers  # type: ignore[assignment]

        def fake_call(provider, *args, **kwargs):
            if provider.name in ("gemini", "openrouter"):
                raise llm_brain.ProviderError(provider.name, "down", 503)
            return {"role": "assistant", "content": "Fallback works.", "tool_calls": [],
                    "_provider": provider.name, "_model": "m"}

        llm_brain._call_provider = fake_call  # type: ignore[assignment]
        try:
            result = self.brain.chat("hello", history=[])
            self.assertEqual(result.provider, "groq")
            self.assertEqual(result.reply, "Fallback works.")
        finally:
            llm_brain._providers = original_providers  # type: ignore[assignment]
            llm_brain._call_provider = original_call  # type: ignore[assignment]


if __name__ == "__main__":
    unittest.main()
