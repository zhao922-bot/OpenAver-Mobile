"""Exercise native focal timeouts with a synthetic cascade and steady clock."""
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture(scope="module")
def focal_deadline_harness(tmp_path_factory):
    compiler = os.environ.get("CXX") or shutil.which("clang++") or shutil.which("g++")
    java_home = os.environ.get("JAVA_HOME")
    if not java_home and (javac := shutil.which("javac")):
        java_home = Path(javac).resolve().parents[1]
    if not compiler or not java_home:
        pytest.skip("Native focal deadline tests require a local C++17 compiler and JDK headers")

    build = tmp_path_factory.mktemp("focal_deadline")
    include = Path(java_home) / "include"
    platform_include = {"win32": "win32", "darwin": "darwin"}.get(sys.platform, "linux")
    (build / "android").mkdir()
    (build / "android/log.h").write_text(
        "#define ANDROID_LOG_WARN 5\n"
        "inline int __android_log_print(int, const char*, const char*, ...) { return 0; }\n",
        encoding="ascii",
    )
    source = Path(__file__).resolve().parent / "native/r3_focal_deadline.cpp"
    binary = build / ("focal_deadline.exe" if os.name == "nt" else "focal_deadline")
    subprocess.run([
        compiler, "-std=c++17", "-pthread", f"-I{include}", f"-I{include / platform_include}",
        f"-I{build}", str(source), "-o", str(binary),
    ], cwd=build, check=True, timeout=60)
    return binary


@pytest.mark.parametrize("case", [
    "no_face_after_scan", "cluster_comparisons", "before_publishing_coordinates",
])
def test_native_deadline(focal_deadline_harness, case, tmp_path):
    subprocess.run([focal_deadline_harness, case], cwd=tmp_path, check=True, timeout=10)


def test_worker_abandons_native_timeout(monkeypatch, tmp_path):
    from PIL import Image

    from core.focal import detector, subprocess_runner, worker

    cover = tmp_path / "cover.png"
    Image.new("RGB", (25, 25)).save(cover)
    native_detect = Mock(return_value=-2)
    library = SimpleNamespace(openaver_focal_detect_timed_ratio=native_detect)
    monkeypatch.setattr(detector, "_get_lib", lambda: library)
    monkeypatch.setenv("OPENAVER_MOBILE", "1")
    monkeypatch.setenv("OPENAVER_FOCAL_NATIVE", "1")
    monkeypatch.setattr(subprocess_runner, "_breaker_streak", 0)
    monkeypatch.setattr(subprocess_runner, "_try_external", lambda *_: (None, None))
    monkeypatch.setattr(worker.device_state, "is_disabled", lambda: False)
    record_outcome = Mock()
    monkeypatch.setattr(worker.device_state, "record_outcome", record_outcome)

    focal_worker = worker.FocalWorker(auto_start=False)
    commit = Mock()
    focal_worker.submit("video", 1, str(cover), 0.71, commit)
    focal_worker._process_one()

    assert native_detect.call_args.args[5] == 5000
    record_outcome.assert_called_once_with(
        subprocess_runner.RunnerOutcome(kind="ABANDONED", reason="detect_timeout")
    )
    commit.assert_not_called()
