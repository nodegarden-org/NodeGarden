"""The Standard WiringPlanner and the durable WiringPlan.

    Measurement -> SensorRecipe -> WiringPlanner -> WiringPlan
                                        ^               |
                                   BoardProfile          +-> node config
                                                         +-> wiring guide

The planner answers exactly one question:

    "Given these actual supported hardware instances and this actual board,
     how can they be connected safely and deterministically?"

It does NOT answer "what does the user want to measure?" or "which EC hardware
does the user own?" — both are settled before the planner runs.

Read planner.py for the algorithm, model.py for the plan shape, and
docs/WIRING_PLANNER.md for the contract.
"""

from .errors import PlannerRefusal, planner_error
from .model import PLANNER_VERSION, PLAN_SCHEMA_VERSION

__all__ = [
    "PLANNER_VERSION",
    "PLAN_SCHEMA_VERSION",
    "PlannerRefusal",
    "planner_error",
]
