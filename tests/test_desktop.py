"""Режим «внутри REVER CRM»: embedded.json в папке данных выключает окно, значок и автозапуск."""
import argparse

from printhub import desktop


def test_embedded_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "data_dir", lambda: tmp_path)
    args = argparse.Namespace(no_tray=False, no_browser=False)
    assert desktop.apply_embedded(args, tmp_path) is False
    assert not args.no_tray and not args.no_browser
    (tmp_path / "embedded.json").write_text("{}")
    assert desktop.embedded_mode() is True
    assert desktop.apply_embedded(args, tmp_path) is True
    assert args.no_tray and args.no_browser
