"""sleep-recorder-service leaves a complete compressed copy when the recording ends, however it ends."""
from __future__ import annotations

import getpass
import gzip
import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent / "sleep-recorder-service.sh"
COLLECTOR = """import signal, sys, time
out = open(sys.argv[1], "w")
def end(*_):
    out.write("last\\n"); out.close(); sys.exit(0)
signal.signal(signal.SIGTERM, end)
out.write("first\\n"); out.flush()
{then}
"""


def start(tmp_path: Path, then: str, **env: str) -> subprocess.Popen[bytes]:
    (tmp_path / "collect_sensors.py").write_text(COLLECTOR.format(then=then))
    return subprocess.Popen(["sh", str(SCRIPT)], env={
        **os.environ, "SLEEP_HOME": str(tmp_path), "SLEEP_USER": getpass.getuser(), **env})


def files(tmp_path: Path) -> dict[str, Path]:
    return {"".join(p.suffixes): p for p in (tmp_path / "sleep-recordings").iterdir()}


@pytest.mark.parametrize(("then", "status"), [("end()", 0), ("out.close(); sys.exit(3)", 3)])
def test_end_of_the_recording(tmp_path: Path, then: str, status: int) -> None:
    assert start(tmp_path, then).wait(20) == status
    found = files(tmp_path)
    assert set(found) == {".jsonl", ".log", ".jsonl.gz"}
    assert gzip.decompress(found[".jsonl.gz"].read_bytes()) == found[".jsonl"].read_bytes() != b""
    assert found[".jsonl.gz"].stat().st_mode & 0o777 == 0o600


def test_stop_keeps_what_the_collector_writes_last(tmp_path: Path) -> None:
    service = start(tmp_path, "time.sleep(60)")
    deadline = time.monotonic() + 20
    while not ((f := files(tmp_path) if (tmp_path / "sleep-recordings").exists() else {}).get(".jsonl")
               and f[".jsonl"].stat().st_size):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert ".jsonl.gz" not in files(tmp_path)  # not while it records
    service.send_signal(signal.SIGTERM)
    assert service.wait(20) == 0
    assert gzip.decompress(files(tmp_path)[".jsonl.gz"].read_bytes()) == b"first\nlast\n"


def test_failed_compression_leaves_the_recording_alone(tmp_path: Path) -> None:
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "gzip").write_text("#!/bin/sh\necho half\nexit 1\n")
    (fake / "gzip").chmod(0o755)
    assert start(tmp_path, "end()", PATH=f"{fake}:{os.environ['PATH']}").wait(20) == 0
    assert set(files(tmp_path)) == {".jsonl", ".log"}
