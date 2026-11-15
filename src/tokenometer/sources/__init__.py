"""Source registry (Pflichtenheft §3.2, E-13)."""

from __future__ import annotations

from tokenometer import paths
from tokenometer.config import Config
from tokenometer.sources.claude_code import ClaudeCodeSource
from tokenometer.sources.cowork_local import CoworkLocalSource
from tokenometer.sources.plan_usage import PlanUsageSource

# Sources the configuration knows about, in reading order.
KNOWN_SOURCES = ("claude_code", "cowork_local", "plan_usage")
IMPLEMENTED_SOURCES = ("claude_code", "cowork_local", "plan_usage")


def make_source(name: str, config: Config):
    """An instance of an implemented source, configured from config.sources.<name>; None otherwise."""
    cfg = config.get(f"sources.{name}")
    extra = cfg.get("paths") or []
    titles = bool(config.get("store_titles"))
    if name == "claude_code":
        return ClaudeCodeSource(extra_paths=extra, store_titles=titles)
    if name == "cowork_local":
        return CoworkLocalSource(extra_paths=extra, store_titles=titles)
    if name == "plan_usage":
        return PlanUsageSource(extra_paths=extra)
    return None


def default_location(name: str) -> str:
    if name == "claude_code":
        return str(paths.claude_home() / "projects")
    if name == "cowork_local":
        return paths.cowork_default_location()
    if name == "plan_usage":
        return paths.plan_usage_default_location()
    return "-"


def build_sources(config: Config) -> list:
    """Enabled and implemented sources."""
    return [make_source(n, config) for n in IMPLEMENTED_SOURCES
            if config.get(f"sources.{n}").get("enabled", True)]
