"""Build the M5 native regression harness with a local C++17 compiler and JDK."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def native_harness(tmp_path_factory):
    build = tmp_path_factory.mktemp("focal_native_m5")
    compiler = os.environ.get("CXX") or shutil.which("clang++") or shutil.which("g++")
    java_home = os.environ.get("JAVA_HOME")
    if not java_home and shutil.which("javac"):
        java_home = Path(shutil.which("javac")).resolve().parents[1]
    if not compiler or not java_home:
        pytest.skip("M5 native harness requires a local C++17 compiler and JDK headers")
    include = Path(java_home) / "include"
    platform_include = {"win32": "win32", "darwin": "darwin"}.get(sys.platform, "linux")
    (build / "android").mkdir()
    (build / "android/log.h").write_text(
        "#define ANDROID_LOG_WARN 5\n"
        "inline int __android_log_print(int, const char*, const char*, ...) { return 0; }\n"
    )
    binary = build / ("m5_focal.exe" if os.name == "nt" else "m5_focal")
    subprocess.run([
        compiler, "-std=c++17", "-pthread", f"-I{include}", f"-I{include / platform_include}",
        f"-I{build}", str(ROOT / "tests/native/r2_m5_focal_native.cpp"), "-o", str(binary),
    ], cwd=build, check=True)
    return binary


@pytest.mark.parametrize("case", ["abi", "model", "deadline", "concurrent_probe", "jni", "portraits"])
def test_native_contract(native_harness, case, tmp_path):
    bundled = ROOT / "app/src/main/python/core/focal/facefinder"
    subprocess.run([native_harness, case, bundled], cwd=tmp_path, check=True, timeout=20)
