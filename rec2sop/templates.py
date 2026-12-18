"""SOP document templates.

Built-ins: ``sop`` (default), ``tutorial`` (overview + prerequisites +
steps), ``checklist`` (tick-box list, screenshots kept), ``minimal``
(steps only, no header). Or pass a path to your own template file using
``$variable`` placeholders (string.Template syntax; unknown variables
are left untouched, ``$$`` is a literal dollar sign):

    $title  $source  $frame_count  $step_count  $date
    $steps        numbered steps with detail + screenshot markdown
    $checklist    "- [ ] title — detail" lines
    $transcript   narration timeline (empty without subtitles)
"""
from __future__ import annotations
from pathlib import Path
from string import Template

from .i18n import strings

BUILTIN_TEMPLATES = ("sop", "tutorial", "checklist", "minimal")


def _builtin(name: str, lang: str) -> str:
    s = strings(lang)
    if name == "tutorial":
        return (f"# $title\n\n> {s['source']}\n\n"
                f"## {s['overview']}\n\n"
                f"## {s['prerequisites']}\n\n{s['prerequisites_body']}\n\n"
                f"$steps")
    if name == "checklist":
        return (f"# $title\n\n> {s['source']}\n\n"
                f"## {s['checklist']}\n\n$checklist\n\n$steps")
    if name == "minimal":
        return "# $title\n\n$steps"
    return f"# $title\n\n> {s['source']}\n\n$steps"  # sop (default)


def load_template(template: str | None, lang: str = "zh") -> str:
    """Resolve a built-in name or a template file path to template text."""
    if not template or template == "sop":
        return _builtin("sop", lang)
    if template in BUILTIN_TEMPLATES:
        return _builtin(template, lang)
    path = Path(template)
    if path.is_file():
        return path.read_text(encoding="utf-8")
    raise ValueError(
        f"unknown template {template!r}: use one of "
        f"{', '.join(BUILTIN_TEMPLATES)} or a path to a template file")


def render_template(template: str | None, context: dict,
                    lang: str = "zh") -> str:
    text = load_template(template, lang)
    # The built-ins embed the localized source line with {name}-style
    # placeholders; fill those first, then $variables.
    s = strings(lang)
    from .export import md_escape
    source_line = s["source"].format(
        name=md_escape(" ".join(
            str(context.get("source", "")).split()).replace("`", "'")),
        frames=context.get("frame_count", 0),
        steps=context.get("step_count", 0))
    text = text.replace(s["source"], source_line)
    ctx = {k: str(v) for k, v in context.items()}
    # Title/source land in headings / inline code: keep them on one
    # line and unable to break out of the backtick span. $steps and
    # $checklist are markdown by design (their step text is escaped
    # where built) and pass through untouched. Title/source/
    # transcript are untrusted text: defang raw HTML / image / link
    # markup so a crafted recording name or subtitle cannot embed a
    # tracking pixel or script in the rendered SOP.
    if "title" in ctx:
        ctx["title"] = md_escape(" ".join(ctx["title"].split()))
    if "source" in ctx:
        ctx["source"] = md_escape(
            " ".join(ctx["source"].split()).replace("`", "'"))
    if "transcript" in ctx:
        ctx["transcript"] = md_escape(ctx["transcript"])
    out = Template(text).safe_substitute(ctx)
    return out.rstrip() + "\n"
