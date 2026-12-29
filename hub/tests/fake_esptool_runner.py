"""A stand-in for the esptool runner, driven by a script.

The flash worker talks to its runner over a one-line-JSON protocol, not over
an import, which is the whole reason the worker can be tested at all: point it
at this module instead and it will run its real staging, its real event
handling, its real timeout and cleanup, against an event stream a test wrote.

Usage from a test:

    cmd = fake_runner_command(events=[...], exit_code=1)
    FlashWorker(session, plan, store, runner_command=cmd).run()

The scenario travels in an environment variable rather than in argv, because
the worker owns argv — it appends the job file path — and a fixture must not
be able to change the interface it is standing in for.
"""

from __future__ import annotations

import json
import os
import sys
import time

SCENARIO_ENV = "NG_FAKE_ESPTOOL_SCENARIO"


def main() -> int:
    raw = os.environ.get(SCENARIO_ENV)
    scenario = json.loads(raw) if raw else {}

    # The job file the worker staged. Read so the fake exercises the same
    # contract as the real runner, and so a test can assert on what it saw.
    job = {}
    if len(sys.argv) > 1:
        try:
            with open(sys.argv[1], "r", encoding="utf-8") as handle:
                job = json.load(handle)
        except (OSError, json.JSONDecodeError):
            job = {}

    total = sum(int(s["size"]) for s in job.get("steps", [])) or 1

    for event in scenario.get("events", []):
        rendered = dict(event)
        # A convenience so scenarios can talk in percentages without knowing
        # the fixture's byte sizes.
        if rendered.pop("_percent", None) is not None:
            pass
        if rendered.get("event") == "progress" and "percent" in rendered:
            percent = float(rendered.pop("percent"))
            rendered["written_bytes"] = int(total * percent / 100.0)
            rendered["total_bytes"] = total
        sys.stdout.write(json.dumps(rendered) + "\n")
        sys.stdout.flush()
        delay = rendered.get("_delay") or event.get("_delay")
        if delay:
            time.sleep(float(delay))

    for line in scenario.get("stderr", []):
        sys.stderr.write(line + "\n")
    sys.stderr.flush()

    # Models a tool that hangs: the worker's timeout must terminate it, and
    # the test must be able to prove the process is really gone afterwards.
    hang = scenario.get("hang_seconds")
    if hang:
        time.sleep(float(hang))

    return int(scenario.get("exit_code", 0))


if __name__ == "__main__":
    sys.exit(main())
