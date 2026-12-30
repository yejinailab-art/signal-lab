import ast
import json
import os
import pathlib
import re
import signal
import subprocess
import sys

import pytest

from signal_lab.cli import main

SRC = pathlib.Path(__file__).parents[1] / "src" / "signal_lab"


@pytest.mark.parametrize("strategy", ["ma", "grid", "dca"])
def test_backtest_prints_buy_and_hold_beside(strategy, capsys):
    assert main(["backtest", strategy, "--regime", "crash", "--start", "2024-03-01"]) == 0
    out = capsys.readouterr().out
    assert "단순 보유" in out and "2024-03-01" in out and "투자 조언이 아니며" in out


def test_compare_table_and_json_agree(tmp_path, capsys):
    path = tmp_path / "out.json"
    assert main(["compare", "--json", str(path), "--seeds", "3"]) == 0
    out = capsys.readouterr().out
    data = json.loads(path.read_text(encoding="utf-8"))
    assert list(data) == ["range", "trend", "crash"]
    crash = data["crash"]["grid"]["summary"]
    assert crash["displayed_return"] > 0 > crash["total_return"]
    assert f"{crash['displayed_return'] * 100:+.2f}%" in out and f"{crash['total_return'] * 100:+.2f}%" in out


def test_errors_are_short_messages(capsys):
    assert main(["backtest", "ma", "--fast", "30", "--slow", "10"]) == 2
    assert main(["backtest", "ma", "--csv", "no-such-file.csv"]) == 2
    assert capsys.readouterr().err.count("오류:") == 2


def test_send_test_only_talks_to_this_computer(monkeypatch, capsys):
    monkeypatch.setenv("SIGNAL_LAB_SECRET", "unit-test-secret-not-real")
    for url in ("https://example.com/webhook", "http://example.com/webhook", "http://127.0.0.1.example.com/"):
        assert main(["send-test", "--url", url]) == 2
    assert "localhost" in capsys.readouterr().err


def test_serve_and_send_test_end_to_end(tmp_path):
    env = {**os.environ, "SIGNAL_LAB_SECRET": "unit-test-secret-not-real", "PYTHONUNBUFFERED": "1",
           "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(SRC.parent)}
    cmd = [sys.executable, "-m", "signal_lab"]
    for auth in ("hmac", "secret"):
        serve = subprocess.Popen(cmd + ["serve", "--port", "0", "--auth", auth, "--db", str(tmp_path / f"{auth}.db")],
                                 env=env, stdout=subprocess.PIPE, encoding="utf-8")
        try:
            url = re.search(r"http://\S+", serve.stdout.readline()).group()
            for scenario in ("ok", "replay", "bad-signature", "stale", "oversized"):
                done = subprocess.run(cmd + ["send-test", "--url", url, "--auth", auth, "--scenario", scenario],
                                      env=env, capture_output=True, encoding="utf-8", timeout=30)
                assert done.returncode == 0, (auth, scenario, done.stdout, done.stderr)
        finally:
            serve.send_signal(signal.SIGTERM)
            serve.wait(10)


def test_package_only_imports_stdlib_numpy_and_optional_matplotlib():
    found = set()
    for path in SRC.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                found.add(node.module.split(".")[0])
    assert found - set(sys.stdlib_module_names) == {"numpy", "matplotlib"}
