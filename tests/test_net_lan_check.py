"""tooling/net_lan_check.py always ends its server and cleans up its credentials. The server here is a fake child
process that opens no socket: it prints what mesh_net.server prints, writes metrics, and on its stop (Ctrl+Break /
SIGINT) deletes its secret file and writes its summary, as the real one does."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from tooling import net_lan_check as tool

pytestmark = pytest.mark.integration

FAKE_SECRET = "fa1e" * 8
FAKE = r'''
import json, pathlib, signal, sys, time
metrics, folder, mode = sys.argv[1], pathlib.Path(sys.argv[2]), sys.argv[3]
if sys.platform == "win32":
    signal.signal(signal.SIGBREAK, signal.default_int_handler)
secret = folder / "mesh-join-secret-fake.txt"
secret.write_text("%s\n")
line = {"t": 1.0, "wall": time.time(), "seconds": 1.0, "ticks": 20, "overruns": 0, "cpu_percent": 1.0,
        "tick_ms": {"p50": 0.1, "p95": 0.2, "max": 0.3}, "memory_bytes": 1, "memory_peak_bytes": 1, "bytes_in": 0,
        "bytes_out": 0, "players": {}, "player_count": 0, "player_seconds": 0.0, "stalled": 0.0}
with open(metrics, "a") as f:
    f.write(json.dumps(line) + "\n" + '{"t": 2.0, "wall": 1')  # (a line cut short, as a killed server leaves)
try:
    print(f"Mesh join secret written to {secret} (each client: --join-secret FILE)", flush=True)
    if mode != "never_ready":
        print("Mesh room listening on 127.0.0.1:46870", flush=True)
    while True:
        time.sleep(0.05)
except KeyboardInterrupt:
    pass
finally:
    secret.unlink()
    with open(metrics, "a") as f:
        f.write("\n" + json.dumps({"summary": True, "seconds": 2.0, "ticks": 40, "overruns": 0, "cpu_percent": 1.0,
                "tick_ms": {"p50": 0.1, "p95": 0.2, "max": 0.3}, "memory_peak_bytes": 1, "bytes_in": 0, "bytes_out": 0,
                "player_seconds": 0.0, "most_players": 0, "stalled": 0.0}) + "\n")
''' % FAKE_SECRET


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """The fake server in place of mesh_net.server; every child process and the run's temp folder recorded."""
    fake, secrets_dir = tmp_path / "fake_server.py", tmp_path / "server_secrets"
    fake.write_text(FAKE, encoding="utf-8")
    secrets_dir.mkdir()
    children: list[subprocess.Popen] = []
    temps: list[Path] = []
    popen, mkdtemp = subprocess.Popen, tempfile.mkdtemp

    class Recorded(popen):  # type: ignore[misc,valid-type]
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            children.append(self)

    def recorded_mkdtemp(**kwargs):
        temps.append(Path(mkdtemp(dir=tmp_path, **kwargs)))
        return str(temps[-1])

    rig = SimpleNamespace(mode="ready", children=children, temps=temps, secrets=secrets_dir, report=tmp_path / "r.md")
    monkeypatch.setattr(subprocess, "Popen", Recorded)
    monkeypatch.setattr(tempfile, "mkdtemp", recorded_mkdtemp)
    monkeypatch.setattr(tool, "STOP_GRACE", 5.0)
    monkeypatch.setattr(tool, "server_command",
                        lambda args, metrics, store: [sys.executable, str(fake), str(metrics), str(secrets_dir), rig.mode])
    rig.args = ["--lan", "192.168.1.20", "--report", str(rig.report), "--minutes", "0.03", "--idle-seconds", "0.5"]
    rig.project = ["--project", str(tmp_path), "--scene", "room"]
    return rig


def assert_ended_and_clean(rig):
    assert rig.children and all(child.poll() is not None for child in rig.children)  # (no server left running)
    assert not list(rig.secrets.iterdir())  # (the server's own secret file deleted)
    assert rig.temps and not any(temp.exists() for temp in rig.temps)  # (store, key files, secret copy deleted)


def test_a_normal_run_ends_its_server_and_deletes_every_credential(rig):
    assert tool.main(rig.args) == 0
    assert_ended_and_clean(rig)
    text = rig.report.read_text(encoding="utf-8")
    assert "## Checklist (expedition" in text and "NEW player" not in text and "40 ticks" in text
    assert FAKE_SECRET not in text and '"key"' not in text


def test_ctrl_c_while_the_server_starts_ends_it(rig, monkeypatch):
    rig.mode = "never_ready"

    def interrupted(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(tool, "time", SimpleNamespace(**{**vars(tool.time), "sleep": interrupted}))
    assert tool.main([*rig.args, *rig.project]) == 130
    assert_ended_and_clean(rig)


def test_a_failed_secret_copy_ends_the_server(rig, monkeypatch):
    def broken(_source, _destination):
        raise OSError("disk full")

    monkeypatch.setattr(tool, "copy_secret", broken)
    assert tool.main([*rig.args, *rig.project]) == 1
    assert_ended_and_clean(rig)
    assert not rig.report.exists()


def test_a_failed_report_keeps_the_metrics_and_ends_the_server(rig, monkeypatch):
    def broken(_path, _text):
        raise OSError("read-only")

    monkeypatch.setattr(tool, "write_report", broken)
    assert tool.main([*rig.args, *rig.project]) == 1
    assert_ended_and_clean(rig)
    kept = rig.report.with_name("r.metrics.jsonl")
    assert [r.get("summary", False) for r in tool.read_records(kept)] == [False, True]  # (the cut line skipped)


def test_an_unexpected_error_ends_the_server_and_keeps_the_metrics(rig, monkeypatch):
    def broken(*_args):
        raise RuntimeError("boom")

    monkeypatch.setattr(tool, "build_report", broken)
    with pytest.raises(RuntimeError, match="boom"):
        tool.main([*rig.args, *rig.project])
    assert_ended_and_clean(rig)
    assert rig.report.with_name("r.metrics.jsonl").exists()


def test_a_report_folder_that_does_not_exist_is_refused_before_anything_starts(rig, capsys):
    with pytest.raises(SystemExit):
        tool.main(["--lan", "192.168.1.20", "--report", str(rig.report.parent / "missing" / "r.md")])
    assert not rig.children and not rig.temps
    assert "is not a folder" in capsys.readouterr().err
