"""按 Swagger 的顺序走完一次对话，用本地模型记录下一轮真正收到的消息。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from app.api.pi import demo, session
from app.main import app


class LocalModel:
    def bind_tools(self, tools):
        return self

    async def astream(self, messages):
        self.last_request = messages
        if messages[-1].text == "A":
            yield AIMessage(content="", tool_calls=[
                {"id": "lookup", "name": "lookup_architecture", "args": {"topic": "agent-loop"}}
            ])
        else:
            yield AIMessage(content="回答")

    async def ainvoke(self, messages):
        self.old_text = messages[-1][1]
        return AIMessage(content="旧问题摘要")


class PiLessons(unittest.TestCase):
    def setUp(self):
        Path(".tmp").mkdir(exist_ok=True)
        folder = self.enterContext(tempfile.TemporaryDirectory(dir=".tmp"))
        self.enterContext(patch.object(session, "SESSION_ROOT", Path(folder)))
        self.model = LocalModel()
        self.enterContext(patch.object(demo, "get_deepseek_model", return_value=self.model))
        self.client = self.enterContext(TestClient(app))

    def ask(self, question):
        response = self.client.post("/api/v1/pi/run", json={"session_id": "lesson", "query": question})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_four_requests(self):
        path = "/api/v1/pi/sessions/lesson"
        first = self.ask("A")
        self.assertIsInstance(self.model.last_request[-1], ToolMessage)
        self.assertEqual(self.model.last_request[-1].tool_call_id, "lookup")
        a = first["session"]["leaf_id"]
        b = self.ask("B")["session"]["leaf_id"]
        before = self.client.get(path).json()
        self.assertIn(a, before["next_context_ids"])

        # 连续压缩两次，旧摘要仍在文件里，但模型只需看最新的一份。
        for _ in range(2):
            compact = self.client.post(path + "/compact").json()
        self.assertIn("[user]\nA", self.model.old_text)
        self.assertNotIn("[user]\nB", self.model.old_text)
        after = self.client.get(path).json()
        self.assertEqual(after["next_context_ids"], [
            compact["compaction_entry_id"], compact["first_kept_entry_id"], b,
        ])
        self.ask("追问")
        summaries = [m for m in self.model.last_request if "旧问题摘要" in m.text]
        self.assertEqual(len(summaries), 1)

        # 切回 A 后，模型不能看到 B，但用户仍然能在历史中找到它。
        branch = self.client.post(path + "/branch", json={"entry_id": a}).json()
        self.assertEqual(branch["leaf_id"], a)
        self.ask("C")
        self.assertEqual([m.text for m in self.model.last_request if m.type == "human"], ["A", "C"])
        history = self.client.get(path).json()
        self.assertNotIn(b, history["next_context_ids"])
        self.assertIn(b, [entry["id"] for entry in history["all_entries"]])

    def test_missing_and_short_sessions(self):
        path = "/api/v1/pi/sessions/lesson"
        self.assertEqual(self.client.get(path).status_code, 404)
        self.ask("只有一轮")
        self.assertEqual(self.client.post(path + "/compact").status_code, 409)
        self.assertEqual(self.client.post(path + "/branch", json={"entry_id": "missing"}).status_code, 404)
        self.assertEqual(self.client.post("/api/v1/pi/run", json={"query": ""}).status_code, 422)
