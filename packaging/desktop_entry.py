"""Desktop entry point: what the packaged binary runs.

No arguments = desktop mode (local server + browser). Any CLI
arguments pass through, so the same binary works as the CLI.
"""
import sys

from rec2sop.__main__ import main

if __name__ == "__main__":
    argv = sys.argv[1:] or ["desktop"]
    raise SystemExit(main(argv))
