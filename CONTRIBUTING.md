# Contributing

Thanks for helping rec2sop turn recordings into documents.

## Dev setup

```bash
git clone https://github.com/tzq-tzq178/rec2sop rec2sop && cd rec2sop
pip install -e .            # Python >= 3.10, ffmpeg in PATH
python -m unittest discover -s tests -v
rec2sop examples/demo.mp4 -o /tmp/sop.md --mock   # zero-key smoke run
rec2sop serve --mock                              # web UI demo
```

No API key is needed for development: `--mock` exercises the full
pipeline with placeholder steps, and the test suite runs in mock mode.

## Guidelines

- Read `DECISIONS.md` before changing the pipeline — several choices
  (hybrid keyframes, sequential dedup, zero-dependency web UI) look
  odd until you know why.
- Keep dependencies minimal. The only runtime dependency is Pillow;
  new hard dependencies need a strong reason recorded in
  `DECISIONS.md`.
- Never commit API keys, tokens, or recordings containing personal
  data. Keys come from environment variables only.
- Add or update tests for behavior changes; CI must stay green on
  Python 3.10, 3.11 and 3.12.
- Regenerate demo assets with `python3 tools/make_demo_assets.py`
  if example output changes.

## Especially welcome

- Real-recording failure cases (cursor trails, animations,
  notifications) — a short clip + what went wrong is gold. Redact
  anything sensitive first.
- Click-point annotation on screenshots.
- Additional export targets and SOP templates.
