"""Live tests of sw_batch, sw_context and tools.<name> in scripts (marked solidworks).

They run the whole server - the registered tools, the guard, the job queue - in a process of
its own, as a client would use it: scripts/batch_live_check.py (rollback, dialogs, dry run, the
view and the tree after every outcome) and scripts/batch_benchmark.py (the ten-step plan against
the same ten calls one by one). Both work on parts they create and close them again."""

import json
import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.solidworks

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCENARIOS = ["rollback_unsaved", "rollback_saved", "rollback_new_documents", "rollback_unverifiable",
             "ui_after_every_outcome", "dry_run", "deferred_parameters", "context", "code_mode",
             "heavy_goes_to_a_job", "dialog_cancelled", "dialog_question"]
GDI_STOP_PCT = 75.0


def _run(script, *args):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    done = subprocess.run([sys.executable, os.path.join(REPO, "scripts", script), *args], env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    return done.stdout or "", done.stderr or ""


@pytest.fixture(scope="module")
def solidworks_running():
    from solidworks_mcp.rbr import health
    load = health.sldworks_gui()
    if not load:
        pytest.skip("SolidWorks is not running")
    if load.get("gdi_pct", 0) >= GDI_STOP_PCT:
        pytest.skip(f"SolidWorks holds {load['gdi_pct']}% of its GDI objects: restart it first")


@pytest.fixture(scope="module")
def report(solidworks_running, tmp_path_factory):
    out, err = _run("batch_live_check.py", str(tmp_path_factory.mktemp("batch_live")))
    last = next((line for line in reversed(out.splitlines()) if line.startswith("{")), None)
    assert last, f"no report from batch_live_check.py:\n{out[-2000:]}\n{err[-2000:]}"
    return json.loads(last)


@pytest.mark.parametrize("name", SCENARIOS)
def test_scenario(report, name):
    if "solidworks" in report:
        pytest.skip(str(report["solidworks"].get("error")))
    assert name in report, f"scenario {name} did not run"
    assert report[name].get("ok"), json.dumps(report[name], ensure_ascii=False, default=str)[:3000]


def test_a_plan_makes_the_same_part_as_its_steps_one_by_one_and_is_not_slower(solidworks_running, tmp_path):
    out, err = _run("batch_benchmark.py", str(tmp_path), "--runs", "1")
    rows = [json.loads(line) for line in out.splitlines() if line.startswith('{"run"')]
    assert rows, f"no result from batch_benchmark.py:\n{out[-2000:]}\n{err[-2000:]}"
    row = rows[0]
    assert row["same_part"], (row["one_by_one"]["fingerprint"], row["batch"]["fingerprint"])
    assert row["batch"]["fingerprint"]["step_solids"] == 1
    assert row["ratio"] < 1.0, row["ratio"]
