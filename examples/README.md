# Examples

All examples run with `--mock` (zero key, placeholder steps) so you can
see the pipeline and output shape first. Drop `--mock` and set a
provider key for real steps (see the main README).

| File | What it is |
|---|---|
| `demo.mp4` | Simulated 18s recording: create a meeting note, share it. Ground truth in `ground_truth.json` (6/6 steps with a real model). |
| `hard.mp4` | Hard simulated 32s expense report: scrolling, dropdown, similar modals, 15px small print, blur. Ground truth in `hard_ground_truth.json`; output in `hard-out/` (10/10 steps, precision 10/12). |
| `demo-narration.srt` | Narration subtitles aligned to `demo.mp4` (subtitle fusion demo). |
| `templates/team-wiki.md` | Custom document template (`$title/$steps/$checklist/$transcript/...`). |
| `plugins/prefix_titles.py` | Example plugin hook (`transform_steps`). |

## Recipes

```bash
# 1. Basic mock run
rec2sop examples/demo.mp4 -o sop.md --mock

# 2. Narration fusion + custom template
rec2sop examples/demo.mp4 -o narration-out --mock \
  --subtitles examples/demo-narration.srt \
  --template examples/templates/team-wiki.md \
  --title "会议记录 SOP"

# 3. Built-in templates / languages
rec2sop examples/demo.mp4 -o checklist-out --mock --template checklist
rec2sop examples/demo.mp4 -o sop-en.md --mock --lang en

# 4. Batch: a directory of recordings -> SOP library + index
rec2sop examples/ -o sop-library --mock --jobs 2
# (scans demo.mp4 + hard.mp4; use your own folder in real life)

# 5. Quality gate (CI-friendly): exit 3 below the bar
rec2sop examples/demo.mp4 -o sop-out --mock --min-quality 70
rec2sop check sop-out --min-quality 70

# 6. Plugin hooks (opt-in local .py only)
rec2sop examples/demo.mp4 -o sop-out --mock \
  --plugin-dir examples/plugins

# 7. Web UI / API service / desktop
rec2sop serve --mock                 # http://127.0.0.1:8765
rec2sop serve --api-token "$TOKEN"   # bearer auth on /api/*
rec2sop desktop --mock               # serve + open browser
```

Honest note: both recordings are simulated. Real recordings add cursor
trails, animations and notification noise — review generated steps in
the web UI before publishing.
