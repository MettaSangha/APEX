"""APEX agent orchestration.

The only agent in this package is the deterministic, synthetic-data research
agent.  It produces an immutable registry record and never executes trades.
"""

from .research_agent import (
    DEFAULT_REGISTRY_PATH,
    PAPER_ONLY,
    AgentError,
    AgentReport,
    ResearchAgent,
)

__all__ = [
    "DEFAULT_REGISTRY_PATH",
    "PAPER_ONLY",
    "AgentError",
    "AgentReport",
    "ResearchAgent",
]