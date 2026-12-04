"""Compatibility entry point for the research pipeline.

The implementation lives in :mod:`apex.research.engine`; this module exists so
imports that name the pipeline directly work while the implementation remains
one place.
"""

from .engine import ResearchError, run_research, write_research_report

__all__ = ["ResearchError", "run_research", "write_research_report"]
