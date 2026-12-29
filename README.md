# Agent Harness

A small command-line agent built in Python on the Gemini API, written to be
read top-to-bottom as a learning project. One file (`agent.py`) runs a chat
loop and gives the model tools to work with files on this machine.

## Setup

```bash
python3 -m venv .venv                      # on machines with pip bundled
# this box has neither pip nor curl, so bootstrap pip instead:
python3 -m venv --without-pip .venv
.venv/bin/python -c "import urllib.request; urllib.request.urlretrieve('https://bootstrap.pypa.io/get-pip.py','/tmp/get-pip.py')"
.venv/bin/python /tmp/get-pip.py -q
.venv/bin/pip install -r requirements.txt
```

Configuration comes from the environment, never from code:

```bash
export GEMINI_API_KEY="your-key"      # required
export GEMINI_MODEL="gemini-2.5-flash"  # optional, this is the default
```

## Run

```bash
.venv/bin/python agent.py
```

You get a `you>` prompt. Type a request, the agent answers, and it may run
tools along the way. Type `exit` to quit. Conversation history is kept for
the whole session and sent with every call.

## Using the harness

- Ask in plain language: "list the files here", "find all TODOs in this
  repo", "write a notes.md summarizing agent.py", "move notes.md to trash".
- Tools the model can call: `bash`, `cd`, `list_dir`, `read_file`,
  `write_file`, `find`, `grep`, `cp`, `rm`, plus `safe_delete` and
  `restore`.
- `bash` and `rm` always ask `y/N` before running; anything else runs
  directly, so word your requests accordingly.
- `cd` persists between tool calls inside one session; relative paths follow
  it. The starting directory is wherever you launched the agent from.
- `safe_delete` moves a file into `.trash/` next to `agent.py` and records
  its original path; `restore("part-of-the-name")` puts it back. If the
  original path is taken, the file returns as `name-1.ext` instead of
  overwriting.
- Per turn the model gets at most 10 tool round-trips, bash commands are
  capped at 30 seconds, and long tool output is truncated before it is sent
  back to the model.
- Tool errors are returned to the model as `ERROR: ...` text, so it can
  correct itself; the harness itself does not crash on them.

## Files

- `agent.py` — the whole harness: chat loop, tool schema, tool execution.
- `smoke_test.py` — runs every tool locally with fake model calls; no API
  key needed. Check changes with `.venv/bin/python smoke_test.py`.
- `.trash/` — created on first `safe_delete`; holds deleted files and
  `index.json` mapping them to their original paths.
