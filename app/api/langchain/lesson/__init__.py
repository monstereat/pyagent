"""Route aggregation for the LangGraph lesson examples."""

from importlib import import_module

from fastapi import APIRouter


router = APIRouter(prefix="/api/v1/langchain")

_LESSON_MODULES = (
    "01_workflow",
    "02_routing",
    "02_routing_methods",
    "03_plan_and_execute",
    "04_reflection",
    "05_multi_agent",
    "06_human_in_the_loop",
    "07_task_pause",
)

for module_name in _LESSON_MODULES:
    module = import_module(f"{__name__}.{module_name}")
    router.include_router(module.router)

react_router = import_module(f"{__name__}.ReAct.langchain").router
router.include_router(import_module(f"{__name__}.ReAct.langgraph").router)
