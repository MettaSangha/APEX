"""Quantitative research pipeline modules."""

from .dataset import (
    ChronologicalSplit,
    Dataset,
    WalkForwardFold,
    build_dataset,
    purged_walk_forward,
    split_chronological,
)
from .engine import ResearchError, run_research, write_research_report
from .features import DEFAULT_WARMUP_BARS, FEATURE_NAMES, build_features
from .labels import make_labels

__all__ = [
    "ChronologicalSplit",
    "Dataset",
    "DEFAULT_WARMUP_BARS",
    "FEATURE_NAMES",
    "WalkForwardFold",
    "build_dataset",
    "build_features",
    "make_labels",
    "purged_walk_forward",
    "run_research",
    "split_chronological",
    "write_research_report",
]