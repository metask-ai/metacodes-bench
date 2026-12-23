"""Reports whether an analysis engine is ready, by the check AutoFA makes when it starts."""
from __future__ import annotations

import sys
from pathlib import Path

from bench.harbor.fa import runner


def problem(harness: str) -> str:
    from autofa.taxonomy.agentic_review import HarnessNotFoundError, _preflight_harness

    settings = runner.subscription_settings(harness)
    try:
        _preflight_harness(harness, settings.claude_cli if harness == "claude" else settings.codex_cli)
    except (FileNotFoundError, HarnessNotFoundError) as exc:
        return str(exc)
    return ""


if __name__ == "__main__":
    runner.use_autofa_home(Path(sys.argv[1]))
    found = problem(sys.argv[2])
    print(found)
    sys.exit(1 if found else 0)
