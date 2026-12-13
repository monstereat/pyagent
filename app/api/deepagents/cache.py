"""回答缓存可以省掉一次调用。输入前缀缓存仍要请求模型生成新回答。"""

from fastapi import APIRouter
from langchain_core.caches import InMemoryCache
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from pydantic import BaseModel, Field

from app.api.langchain.deepseek import get_deepseek_model

router = APIRouter(tags=["DeepAgents 学习 Demo"])


class CacheRequest(BaseModel, extra="forbid", str_strip_whitespace=True):
    question: str = Field(default="请解释 task 的作用。", min_length=1, max_length=500)
    # 默认不请求 DeepSeek，避免初学者在 Swagger 点一下就产生费用。
    check_deepseek_prefix: bool = False


# LangChain 会在生成前调用 lookup。记录这一步才能判断相同回答是不是从缓存读出来的。
class TraceCache(InMemoryCache):
    def __init__(self):
        super().__init__()
        self.hits = []

    def lookup(self, prompt, llm_string):
        answer = super().lookup(prompt, llm_string)
        self.hits.append(answer is not None)
        return answer


@router.post("/cache/run", summary="同一个问题问两次，模型实际回答了几次？",
             description="默认只在本机比较三次回答。打开 check_deepseek_prefix 会额外发出两次真实模型请求，可能产生费用。")
# 第三次只换系统要求，看看相同的问题还能不能沿用旧答案。
# 只缓存纯问答。写文件、权限判断和审批必须每次重新执行。
def run_cache(req: CacheRequest):
    # 每次实验新建缓存，防止不同人的提问互相影响。
    cache = TraceCache()
    model = FakeListChatModel(cache=cache, responses=["本地生成的第一份回答", "本地生成的第二份回答", "第三份回答"])
    attempts = []
    for instruction in ["简要回答", "简要回答", "举例回答"]:
        answer = model.invoke([("system", instruction), ("user", req.question)])
        attempts.append({"system": instruction, "cache_hit": cache.hits[-1], "answer": answer.text})
    result = {"attempts": attempts, "generations": cache.hits.count(False), "prefix_usage": []}

    if req.check_deepseek_prefix:
        # 固定说明放前面，不同问题放末尾。两次都请求服务商，是否命中由实际返回值决定。
        provider = get_deepseek_model().model_copy(update={"cache": False})
        for question in [req.question, req.question + " 请再给一个例子。"]:
            message = provider.invoke([("system", "你是 DeepAgents 学习导师，用两句话回答。"), ("user", question)])
            usage = message.usage_metadata or {}
            result["prefix_usage"].append({"input_tokens": usage.get("input_tokens"),
                                           "cache_read": (usage.get("input_token_details") or {}).get("cache_read")})
    return result
