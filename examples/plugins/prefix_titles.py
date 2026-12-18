"""Example rec2sop plugin: prefix step titles + log quality.

Copy to a folder of your own and run:
    rec2sop rec.mp4 --plugin-dir ./my-plugins
Plugins are opt-in local code; rec2sop never downloads any.
"""


def transform_steps(steps, context):
    for s in steps:
        if not s["title"].startswith("▶"):
            s["title"] = "▶ " + s["title"]
    return steps


def on_quality(report, context):
    print(f"[plugin] quality {report['score']}/100 "
          f"({report['grade']}), {len(report['issues'])} issue(s)")
