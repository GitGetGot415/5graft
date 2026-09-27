import os
from pathlib import Path
import subprocess
import sys


def test_windowed_errors_qt_messages_threads_and_fault_traces_are_saved(tmp_path):
    source = """
import sys, threading, faulthandler
from PySide6.QtCore import qWarning
from fivegraft import diagnostics
sys.stderr = None
diagnostics.install_diagnostics(sys.argv[1])
assert faulthandler.is_enabled()
qWarning('test Qt diagnostic')
def fail():
    raise ValueError('test thread diagnostic')
thread = threading.Thread(target=fail)
thread.start()
thread.join()
faulthandler.dump_traceback(file=diagnostics._fault_stream)
raise RuntimeError('test windowed diagnostic')
"""
    result = subprocess.run([sys.executable, "-c", source, str(tmp_path)],
                            capture_output=True, timeout=20,
                            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")})
    assert result.returncode == 1
    log = (tmp_path / "app.log").read_text(encoding="utf-8")
    assert "test Qt diagnostic" in log
    assert "test thread diagnostic" in log
    assert "RuntimeError: test windowed diagnostic" in log
    assert "Traceback (most recent call last)" in log
    assert "<module>" in (tmp_path / "crash.log").read_text(encoding="utf-8")
