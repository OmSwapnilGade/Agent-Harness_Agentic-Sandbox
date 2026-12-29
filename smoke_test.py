#!/usr/bin/env python3
"""Smoke tests for the agent's tools. Run: .venv/bin/python smoke_test.py

No API key needed: this drives Harness.run with fake function calls."""

import shutil
import tempfile
from pathlib import Path

import agent
from agent import Harness
from google.genai import types


def call(tool: str, **args) -> str:
    return Harness.run(h, types.FunctionCall(name=tool, args=args))


root = Path(tempfile.mkdtemp(prefix="agent-smoke-"))
h = Harness()
h.cwd = root
h.confirm = lambda name, args: True  # auto-approve in tests

if agent.TRASH_DIR.exists():
    shutil.rmtree(agent.TRASH_DIR)  # start with an empty trash

try:
    (root / "sub").mkdir()
    (root / "a.txt").write_text("hello agent\n")
    (root / "sub" / "b.txt").write_text("needle here\n")

    assert "a.txt" in call("list_dir")
    assert call("write_file", path="c.md", content="# notes\n").startswith("wrote")
    assert "notes" in call("read_file", path="c.md")
    assert str(root / "a.txt") in call("find", pattern="*.txt")
    assert "b.txt" in call("grep", pattern="needle")
    assert "hi" in call("bash", command="echo hi")
    call("cp", src="a.txt", dst="sub/a-copy.txt")
    assert (root / "sub" / "a-copy.txt").exists()

    # cd persists and relative paths follow it
    call("cd", path="sub")
    assert "b.txt" in call("list_dir", path=".")
    assert "hello" in call("read_file", path="../a.txt")
    call("cd", path=str(root))

    # errors come back as text, not exceptions
    assert call("read_file", path="missing.txt").startswith("ERROR:")
    assert call("cd", path="missing.txt").startswith("ERROR:")

    # bash timeout
    agent.CMD_TIMEOUT = 1
    assert "timed out" in call("bash", command="sleep 5")
    agent.CMD_TIMEOUT = 30

    # truncation of long output
    assert "[truncated]" in agent.truncate("x" * 10_000)

    # custom tools: safe_delete moves to .trash, restore brings it back
    result = call("safe_delete", path="a.txt")
    assert "moved" in result and not (root / "a.txt").exists()
    assert agent.TRASH_DIR.is_dir()  # trash lives next to agent.py
    (root / "a.txt").write_text("someone recreated a.txt\n")  # original path now busy
    assert "restored" in call("restore", name="a.txt")
    assert (root / "a-1.txt").exists()  # restored without overwriting
    shutil.rmtree(agent.TRASH_DIR)

    # rm is destructive and goes through when approved
    call("rm", path="c.md")
    assert not (root / "c.md").exists()

    print("all tool smoke tests passed")
finally:
    shutil.rmtree(root)
    if agent.TRASH_DIR.exists():
        shutil.rmtree(agent.TRASH_DIR)
