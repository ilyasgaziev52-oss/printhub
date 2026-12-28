"""macOS (Mac mini как сервер): архив выпуска и автообновление — новая версия рядом, переключение ссылки."""
import json
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from printhub import updater

ROOT = Path(__file__).resolve().parents[1]


def _build_archive(tmp_path, version):
    out = subprocess.run(["bash", str(ROOT / "packaging" / "build_macos.sh"), version], cwd=ROOT,
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    a = ROOT / "dist" / f"REVER3D-macOS-{version}.tar.gz"
    moved = tmp_path / a.name
    os.replace(a, moved)
    os.replace(str(a) + ".sha256", str(moved) + ".sha256")
    return moved


def test_build_macos_archive(tmp_path):
    a = _build_archive(tmp_path, "9.9.1")
    with tarfile.open(a) as t:
        names = t.getnames()
    assert "REVER3D-macOS-9.9.1/printhub/__init__.py" in names
    assert "REVER3D-macOS-9.9.1/printhub/web/index.html" in names
    assert "REVER3D-macOS-9.9.1/packaging/macos/install.sh" in names
    assert "REVER3D-macOS-9.9.1/packaging/macos/requirements-mac.txt" in names
    assert not any("__pycache__" in n for n in names)
    sha = (Path(str(a) + ".sha256")).read_text().split()[0]
    assert sha == updater._sha256(a)
    assert updater.MAC_ASSET_RE.match(a.name) and not updater.ASSET_RE.match(a.name)


@pytest.mark.skipif(os.name == "nt", reason="ссылки и bash — как на macOS")
def test_install_macos_switches_current(tmp_path):
    base = tmp_path / "REVER3D"
    old = base / "versions" / "0.3.40"
    (old / "printhub").mkdir(parents=True)
    (old / "installed.json").write_text('{"version": "0.3.40"}')
    older = base / "versions" / "0.3.30"
    older.mkdir(parents=True)
    os.symlink(old, base / "current")
    (base / "venv" / "bin").mkdir(parents=True)
    calls = tmp_path / "uv-calls.txt"
    fake_uv = tmp_path / "uv"
    fake_uv.write_text(f"#!/bin/sh\necho \"$@\" >> '{calls}'\n")
    fake_uv.chmod(0o755)
    (base / "uv-path.txt").write_text(str(fake_uv))
    a = _build_archive(tmp_path, "0.3.99")
    os.environ["REVER3D_ROOT"] = str(base)
    try:
        dest = updater.install_macos(a, "0.3.99", old)
    finally:
        os.environ.pop("REVER3D_ROOT")
    assert dest == base / "versions" / "0.3.99"
    assert (base / "current").resolve() == dest.resolve()
    assert json.loads((dest / "installed.json").read_text())["platform"] == "macos"
    assert (dest / "printhub" / "updater.py").is_file()
    assert "requirements-mac.txt" in calls.read_text()                 # библиотеки ставятся тем же uv
    assert old.is_dir() and not older.exists()                         # предыдущая осталась, старше — убрана
    with pytest.raises(RuntimeError):
        updater.install_macos(a, "../evil", dest)
