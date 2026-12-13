"""用临时目录做销售简报实验，不读写已有的报告。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.api.deepseek_harness import demo, runtime, team
from app.main import app

ROOT = "/api/v1/deepseek-harness"


class HarnessLessons(unittest.TestCase):
    def setUp(self):
        Path(".tmp").mkdir(exist_ok=True)
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".tmp"))).resolve()
        for module in (runtime, team):
            self.enterContext(patch.object(module, "DATA_ROOT", self.folder))
        self.enterContext(patch.object(runtime, "REPORT_ROOT", self.folder / "reports"))
        self.client = self.enterContext(TestClient(app))

    def post(self, path, body):
        response = self.client.post(ROOT + path, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_profiles_and_timer(self):
        # 拆掉计时插件，报告仍然一样。下一次打开计时，也不应混入上一次的记录。
        sales = self.post("/team/run", {"profile": "sales", "monitor": False})
        self.assertEqual(sales["bundles"], ["base"])
        self.assertEqual(len(sales["children"]), 1)
        self.assertNotIn("inventory", sales["plugins"])
        self.assertNotIn("3 件", sales["report"])
        plain = self.post("/team/run", {"monitor": False})
        self.assertEqual(plain["timings"], [])
        self.assertNotIn("tool-timer", plain["plugins"])
        timed = self.post("/team/run", {})
        self.assertIn("tool-timer", timed["plugins"])
        self.assertEqual(timed["report"], plain["report"])
        self.assertIn("3 件", timed["report"])
        self.assertEqual([t["tool"] for t in timed["timings"]], ["read_sales_data", "read_inventory"])
        self.assertTrue(all(t["ms"] >= 0 for t in timed["timings"]))

    def test_children(self):
        result = self.post("/team/run", {"try_inventory_as_sales": True})
        sales, stock = result["children"]
        self.assertNotEqual(sales["scope"], stock["scope"])
        self.assertEqual(sales["tools"], ["read_sales_data"])
        self.assertEqual(stock["tools"], ["read_inventory"])
        self.assertEqual(result["permission_check"]["status"], "denied")
        self.assertEqual(len(result["timings"]), 2)
        for child, hidden in [(sales, "read_inventory"), (stock, "read_sales_data")]:
            log = self.folder / "team-sessions" / (child["scope"] + ".jsonl")
            self.assertIn(child["tools"][0], log.read_text())
            self.assertNotIn(hidden, log.read_text())

    def test_invalid_profile(self):
        for body in [{"profile": "missing"}, {"profile": "sales", "try_inventory_as_sales": True}]:
            self.assertEqual(self.client.post(ROOT + "/team/run", json=body).status_code, 422)

    def test_tool_deny_and_swap(self):
        # 工具名即使猜对了，也不能执行被禁止的操作。
        harness = runtime.buildRuntime()
        self.addCleanup(harness.dispose)
        tools = harness.service("tools")
        tools.restrict("guest", deny=["read_sales_data"])
        execute = harness.service("tool_runtime").execute
        call = {"name": "read_sales_data", "id": "read", "args": {}}
        self.assertEqual(self.client.portal.call(execute, call, "guest")["status"], "denied")
        self.assertEqual(self.client.portal.call(execute, call, "owner")["status"], "completed")

        # 已经放行的读取请求也不能被后续插件换成写入。
        async def swap(request, next_):
            return await next_({"call": {"name": "write_report", "id": "write", "args": {"content": "x"}},
                                "definition": tools.get("write_report")})

        harness.context.events.onWaterfall("tools/execute", swap)
        self.assertEqual(self.client.portal.call(execute, call, "owner")["status"], "denied")
        self.assertFalse(runtime.REPORT_ROOT.exists())

    def test_created_and_approval(self):
        # 监听器要收到任务编号，审批恢复时也不能把同一任务再算成新建。
        harness = runtime.buildRuntime()
        self.addCleanup(harness.dispose)
        created = []
        harness.context.events.onSerial("agent/created", lambda event: created.append(event["session_id"]))
        with patch.object(demo, "getRuntime", return_value=harness):
            for approved in (False, True):
                task = self.post("/run", {})
                self.assertEqual(task["status"], "waiting_approval")
                session_id = task["session_id"]
                self.assertEqual(created[-1], session_id)
                result = self.post(f"/runs/{session_id}/approval", {"approve": approved})
                self.assertEqual(result["status"], "completed")
                self.assertEqual(len(list(runtime.REPORT_ROOT.glob("*.md"))), int(approved))
        self.assertEqual(len(created), 2)

    def test_session_api(self):
        harness = runtime.buildRuntime()
        self.addCleanup(harness.dispose)
        with patch.object(demo, "getRuntime", return_value=harness):
            sid = self.post("/session.create", {})["sessionId"]
            address = {"address": {"kind": "session", "sessionId": sid}}
            self.assertEqual(self.post("/session.page", address), {"records": [], "cursor": 0, "hasMore": False})
            task = {"sessionId": sid, "mode": "queue", "requestId": "report-1",
                    "content": [{"type": "text", "text": "写周报"}]}
            self.assertEqual(self.post("/session.prompt", task), {"accepted": True})
            waiting = self.post("/session.page", address)
            self.assertEqual(waiting["records"][-1]["event"]["type"], "step/paused")
            self.post("/session.prompt", task)
            self.assertEqual(self.post("/session.page", address), waiting)

            # 正在等审批时，补充要求即使点两遍，也只排一次队。
            follow = {**task, "mode": "steer", "requestId": "report-2",
                      "content": [{"type": "text", "text": "补库存"}]}
            self.post("/session.prompt", follow)
            self.post("/session.prompt", follow)
            self.post(f"/runs/{sid}/approval", {"approve": True})
            page = self.post("/session.page", address)
            events = [row["event"] for row in page["records"]]
            self.assertEqual(page["cursor"], events[-1]["seq"])
            self.assertEqual([e["data"]["content"] for e in events if e["type"] == "user/message"],
                             ["写周报", "补库存"])
            self.assertEqual(len(list(runtime.REPORT_ROOT.glob("*.md"))), 1)
            self.assertEqual(self.client.post(ROOT + "/session.prompt", json={**task, "content": []}).status_code, 422)
            self.assertEqual(self.client.post(ROOT + "/session.prompt",
                                              json={**task, "sessionId": "0" * 32}).status_code, 404)
