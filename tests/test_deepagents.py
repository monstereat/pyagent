"""从 FastAPI 的入口测试四组实验，所有文件只写在独立的临时目录。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.deepagents import background, cache, complete, permissions
from app.main import app

ROOT = "/api/v1/deepagents"
TASKS = "/async-subagent/tasks"


class Lessons(unittest.TestCase):
    def setUp(self):
        Path(".tmp").mkdir(exist_ok=True)
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".tmp")))
        for module in (permissions, complete):
            self.enterContext(patch.object(module, "DATA", self.data))
        self.enterContext(patch.object(background, "jobs", {}))
        self.client = self.enterContext(TestClient(app))

    def tearDown(self):
        # 先关掉测试数据库，避免下一个用例读到上一个人的审批。
        for graph in (permissions._file_graph, complete._graph):
            if graph.cache_info().currsize:
                graph().checkpointer.conn.close()
                graph.cache_clear()
        permissions.saver.cache_clear()

    def post(self, path, data, status=200):
        response = self.client.post(ROOT + path, json=data)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_file_rules(self):
        rules = self.client.get(ROOT + "/permissions/rules").json()
        self.assertEqual(rules["researcher"], "inherit main")
        for role, path, status in [
            ("main", "/reports/drafts/a", "completed"),
            ("researcher", "reports//drafts/a", "completed"),
            ("reviewer", "/reports/drafts/a", "denied"),
            ("researcher", "/reports/private/a", "denied"),
            ("main", "/reports-other/a", "denied"),
            ("main", "/memory/a", "approval_required"),
        ]:
            result = self.post("/permissions/run", {"role": role, "path": path})
            self.assertEqual(result["status"], status)
            if status == "denied":
                self.post("/permissions/resume", {"thread_id": result["thread_id"], "approve": True}, 409)
        for path in ("/reports/../work/a", "/", "work\\..\\private"):
            self.post("/permissions/run", {"path": path}, 422)
        bad_edit = self.post("/permissions/run", {"tool": "edit_file", "path": "/work/missing"})
        self.assertEqual(bad_edit["status"], "failed")

    def test_search_never_exposes_hidden_files(self):
        for tool in ("ls", "glob", "grep"):
            reply = self.post("/permissions/run", {"tool": tool, "role": "reviewer", "path": "/"})
            self.assertIn("reports", reply["result"])
            self.assertNotIn("private", reply["result"])
            self.assertNotIn("memory", reply["result"])
        for path in ("/memory/style.md", "/private/raw.md"):
            result = self.post("/permissions/run", {"role": "reviewer", "tool": "read_file", "path": path})
            self.assertEqual(result["status"], "denied")

    def test_approval_is_bound_to_original_arguments(self):
        for answer in (True, False):
            start = self.post("/permissions/run", {"tool": "edit_file", "content": "终稿"})
            self.assertEqual(start["status"], "approval_required")
            decision = {"approve": answer, "thread_id": start["thread_id"]}
            self.post("/permissions/resume", {**decision, "path": "/private/raw.md"}, 422)
            self.post("/permissions/resume", {**decision, "approve": "true"}, 422)
            result = self.post("/permissions/resume", decision)
            self.assertEqual(result["status"], "completed" if answer else "rejected")
            self.assertEqual(result.get("saved"), "销售终稿" if answer else None)
            self.post("/permissions/resume", decision, 409)

    def test_weekly_report(self):
        self.post("/complete/run", {"previous": 0}, 422)
        start = self.post("/complete/run", {})
        self.assertEqual(start["status"], "approval_required")
        self.assertTrue(start["archive"])
        self.assertEqual(len(start["findings"]), 3)
        self.assertEqual([e["result"] for e in start["evaluations"]], ["needs_revision", "satisfied"])
        self.assertNotIn("风险", start["drafts"][0])
        self.assertIn("风险", start["drafts"][1])
        self.assertIn("-18.0%", start["drafts"][1])
        folder = self.data / "complete"
        self.assertFalse(folder.exists())
        decision = {"thread_id": start["thread_id"], "approve": True}
        self.post("/permissions/resume", decision, 409)
        # 关掉原来的连接，重新加载图，验证只靠 SQLite 就能找回待确认的原稿。
        complete._graph().checkpointer.conn.close()
        complete._graph.cache_clear()
        permissions.saver.cache_clear()
        result = self.post("/complete/resume", decision)
        self.assertEqual(result["status"], "published")
        self.assertEqual(result["actions"], start["actions"])
        for action in start["actions"]:
            self.assertEqual((folder / action["path"][1:]).read_text(), action["content"])
        self.post("/complete/resume", decision, 409)
        second = self.post("/complete/run", {"current": 130000, "out_of_stock": 0})
        self.assertIn("82000", second["memory_used"])
        self.assertIn("+30.0%", second["drafts"][-1])
        refused = self.post("/complete/resume", {"thread_id": second["thread_id"], "approve": False})
        self.assertEqual(refused["status"], "rejected")
        denied = self.post("/complete/run", {"destination": "reports/private"})
        self.assertEqual(denied["status"], "denied")
        self.assertEqual(denied["memory_used"], second["memory_used"])
        self.assertEqual(len(list(folder.rglob("*.md"))), 2)

    def test_cache(self):
        self.post("/cache/run", {"question": "  "}, 422)
        with patch.object(cache, "get_deepseek_model") as provider:
            reply = self.post("/cache/run", {})
            provider.assert_not_called()
            self.assertEqual([a["cache_hit"] for a in reply["attempts"]], [False, True, False])
            self.assertEqual(reply["generations"], 2)
            model = provider.return_value.model_copy.return_value
            model.invoke.side_effect = [Mock(usage_metadata=None), Mock(usage_metadata={
                "input_tokens": 100, "input_token_details": {"cache_read": 64}})]
            info = self.post("/cache/run", {"check_deepseek_prefix": True})["prefix_usage"]
            self.assertEqual([u["cache_read"] for u in info], [None, 64])

    def test_local_tasks(self):
        self.post(TASKS, {"description": " "}, 422)
        self.post(TASKS + "/unknown/cancel", {}, 404)
        start = self.post(TASKS, {"delay_seconds": 0})
        path = TASKS + "/" + start["task_id"]
        new = self.post(path + "/update", {"description": "filesystem"})
        self.assertNotEqual(start["run_id"], new["run_id"])
        self.assertEqual(start["thread_id"], new["thread_id"])
        for _ in range(30):
            job = self.client.get(ROOT + path).json()
            if job["status"] == "success":
                break
        self.assertIn("规划", job["result"])
        self.assertIn("文件系统", job["result"])
        self.post(path + "/cancel", {}, 409)
        slow = self.post(TASKS, {"delay_seconds": 60})
        path = TASKS + "/" + slow["task_id"]
        self.post(path + "/update", {"description": "context"})
        self.assertEqual(self.post(path + "/cancel", {})["status"], "cancelled")
        self.assertEqual(self.client.get(ROOT + TASKS).json()[-1]["status"], "cancelled")
        self.post(path + "/cancel", {}, 409)

    def test_remote_tasks(self):
        with patch.dict("os.environ", {"DEEPAGENTS_ASYNC_URL": ""}):
            self.post(TASKS, {"mode": "remote"}, 503)
        client = AsyncMock()
        client.threads.create.return_value = {"thread_id": "thread"}
        client.runs.create.side_effect = [{"run_id": "one"}, {"run_id": "two"}]
        client.runs.get.side_effect = [{"status": s} for s in ("success", "running", "interrupted")]
        client.threads.get.return_value = {"values": {"messages": [{"content": "完成"}]}}
        with patch.object(background, "remote", return_value=(client, "graph")):
            start = self.post(TASKS, {"mode": "remote"})
            path = TASKS + "/" + start["task_id"]
            self.assertEqual(self.client.get(ROOT + path).json()["result"], "完成")
            new = self.post(path + "/update", {"description": "补例子"})
            self.assertEqual(new["run_id"], "two")
            self.assertEqual(self.post(path + "/cancel", {})["status"], "interrupted")
            client.runs.cancel.assert_awaited_once_with("thread", "two", wait=True)
            client.threads.create.side_effect = RuntimeError("private details")
            self.assertNotIn("private", str(self.post(TASKS, {"mode": "remote"}, 502)))

    def test_management_tools(self):
        client = AsyncMock()
        client.threads.create.return_value = {"thread_id": "remote"}
        client.runs.create.side_effect = [{"run_id": "old"}, {"run_id": "new"}]
        client.runs.get.side_effect = [{"status": s} for s in ("running", "running", "running", "interrupted")]
        with patch.object(background, "remote", return_value=(client, "graph")):
            tools = {t.name: t for t in background.management_tools([])}
            invoke = self.client.portal.call
            job = invoke(tools["start_async_task"].ainvoke, {"description": "学习规划"})
            key = {"task_id": job["task_id"]}
            self.assertEqual(invoke(tools["check_async_task"].ainvoke, key)["status"], "running")
            other = {t.name: t for t in background.management_tools([])}
            self.assertEqual(invoke(other["list_async_tasks"].ainvoke, {}), [])
            with self.assertRaises(HTTPException):
                invoke(other["cancel_async_task"].ainvoke, key)
            invoke(tools["update_async_task"].ainvoke, {**key, "description": "补充例子"})
            self.assertEqual(invoke(tools["list_async_tasks"].ainvoke, {})[0]["run_id"], "new")
            self.assertEqual(invoke(tools["cancel_async_task"].ainvoke, key)["status"], "interrupted")
