"""Opt-in local plugins: transform steps / observe quality.

Plugins are plain ``.py`` files in a directory the user explicitly
points at (``--plugin-dir`` or ``REC2SOP_PLUGIN_DIR``). Nothing is
loaded by default and nothing is downloaded: a plugin is code the
user already trusts, same as a shell script in their home dir.

Hook contract (all optional, define what you need)::

    def transform_steps(steps, context): -> list[dict] | None
        # return replacement steps, or None to leave unchanged.
        # context: {lang, video, frames, transcript_source}
    def on_quality(report, context): -> None
        # observe the quality report (e.g. write it somewhere).

A crashing plugin never kills a run: the error becomes a warning and
the un-transformed steps continue. Invalid transform output (not a
list of step dicts with titles) is likewise rejected with a warning.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path


def plugin_dir(explicit: str | Path | None = None) -> Path | None:
    raw = explicit or os.environ.get("REC2SOP_PLUGIN_DIR")
    return Path(raw).expanduser() if raw else None


def load_plugins(directory: str | Path | None) -> tuple[list, list[str]]:
    """Load *.py plugins sorted by filename. Returns (modules, warnings)."""
    modules, warnings = [], []
    if not directory:
        return modules, warnings
    directory = Path(directory).expanduser()
    if not directory.is_dir():
        return modules, [f"plugin dir not found: {directory}"]
    for path in sorted(directory.glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(
                f"rec2sop_plugin_{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            modules.append(module)
        except Exception as e:  # broken plugin must not kill the run
            warnings.append(f"plugin {path.name} failed to load: {e}")
    return modules, warnings


def _valid_steps(value) -> bool:
    return (isinstance(value, list) and bool(value) and all(
        isinstance(s, dict) and str(s.get("title", "")).strip()
        for s in value))


def apply_plugins(modules: list, steps: list[dict],
                  context: dict) -> tuple[list[dict], list[str]]:
    warnings: list[str] = []
    for module in modules:
        hook = getattr(module, "transform_steps", None)
        if not callable(hook):
            continue
        name = getattr(module, "__name__", "plugin").rsplit("_", 1)[-1]
        try:
            result = hook([dict(s) for s in steps], dict(context))
        except Exception as e:
            warnings.append(f"plugin {name} transform_steps failed: {e}")
            continue
        if result is None:
            continue
        if _valid_steps(result):
            steps = result
        else:
            warnings.append(
                f"plugin {name} returned invalid steps; ignored")
    return steps, warnings


def notify_quality(modules: list, report: dict, context: dict) -> list[str]:
    warnings: list[str] = []
    for module in modules:
        hook = getattr(module, "on_quality", None)
        if not callable(hook):
            continue
        name = getattr(module, "__name__", "plugin").rsplit("_", 1)[-1]
        try:
            hook(report, dict(context))
        except Exception as e:
            warnings.append(f"plugin {name} on_quality failed: {e}")
    return warnings
