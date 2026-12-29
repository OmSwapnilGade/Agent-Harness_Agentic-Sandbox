#!/usr/bin/env python3
"""A small Gemini-powered CLI agent harness (learning project)."""

import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

from google import genai
from google.genai import types

MAX_TOOL_STEPS = 10        # tool round-trips allowed per user turn
CMD_TIMEOUT = 30           # seconds for one bash command
MAX_CHARS = 4000          # truncate tool output sent to the model
MAX_LIST = 100            # cap for list/find/grep results
CONFIRM_TOOLS = {"bash", "rm"}  # tools that need a y/n prompt
TRASH_DIR = Path(__file__).resolve().parent / ".trash"


def truncate(text: str) -> str:
    if len(text) > MAX_CHARS:
        return text[:MAX_CHARS] + "\n...[truncated]"
    return text


class Harness:
    """Owns the working directory and runs tool calls."""

    def __init__(self) -> None:
        self.cwd = Path.cwd()

    # ----- context -----------------------------------------------------
    def resolve(self, path: str = ".") -> Path:
        return (self.cwd / path).resolve()

    def system_prompt(self) -> str:
        return (
            "You are a small command-line agent helping with local files.\n"
            f"Operating system: {platform.system()} {platform.release()} ({platform.machine()})\n"
            f"Current working directory: {self.cwd}\n"
            "Tools available: bash, cd, list_dir, read_file, write_file, find, "
            "grep, cp, rm, safe_delete, restore.\n"
            "Rules:\n"
            "- Relative paths are resolved against the current working directory.\n"
            "- Explore first: use list_dir, find, grep and read_file before writing.\n"
            "- Use write_file for creating or editing files; keep changes small.\n"
            "- Use bash only when no dedicated tool fits.\n"
            "- Prefer safe_delete over rm for anything that might matter.\n"
            "- Tools return text; an 'ERROR: ...' result means your call failed, "
            "adjust it and try again.\n"
        )

    # ----- tool schema ---------------------------------------------------
    def tools(self) -> list[types.Tool]:
        def decl(name: str, desc: str, required: list[str], optional: list[str] | None = None):
            names = required + (optional or [])
            props = {k: {"type": "string"} for k in names}
            return types.FunctionDeclaration(
                name=name,
                description=desc,
                parameters=types.Schema(
                    type="OBJECT", properties=props, required=required,
                ),
            )

        return [
            types.Tool(function_declarations=[
                decl("bash", "Run a shell command in the current working directory.",
                     ["command"]),
                decl("cd", "Change the agent's persistent working directory.",
                     ["path"]),
                decl("list_dir", "List entries of a directory.", [], ["path"]),
                decl("read_file", "Read a text file's contents.", ["path"]),
                decl("write_file", "Create or overwrite a file with the given content.",
                     ["path", "content"]),
                decl("find", "Find paths matching a glob pattern, recursively.",
                     ["pattern"], ["path"]),
                decl("grep", "Search file contents line by line for a substring, recursively.",
                     ["pattern"], ["path"]),
                decl("cp", "Copy a file or directory tree.", ["src", "dst"]),
                decl("rm", "Delete a file or directory permanently. Ask only when sure.",
                     ["path"]),
                decl("safe_delete",
                     "Move a file or directory into the .trash folder instead of deleting it.",
                     ["path"]),
                decl("restore",
                     "Restore a file moved to .trash by safe_delete back to its original path.",
                     ["name"]),
            ]),
        ]

    # ----- dispatch ------------------------------------------------------
    def run(self, call) -> str:
        try:
            args = dict(call.args or {})
            if call.name in CONFIRM_TOOLS:
                if not self.confirm(call.name, args):
                    return "Skipped by the user."
            result = getattr(self, f"tool_{call.name}")(**args)
            return truncate(str(result))
        except Exception as exc:  # return errors to the model, never crash
            return f"ERROR: {exc}"

    @staticmethod
    def confirm(name: str, args: dict) -> bool:
        pretty = ", ".join(f"{k}={v!r}" for k, v in args.items())
        answer = input(f"allow {name}({pretty})? [y/N] ").strip().lower()
        return answer in ("y", "yes")

    # ----- tools ---------------------------------------------------------
    def tool_bash(self, command: str) -> str:
        try:
            proc = subprocess.run(
                command, shell=True, cwd=str(self.cwd),
                capture_output=True, text=True, timeout=CMD_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return f"ERROR: command timed out after {CMD_TIMEOUT}s"
        output = (proc.stdout + proc.stderr).strip() or "(no output)"
        return f"exit code: {proc.returncode}\n{output}"

    def tool_cd(self, path: str) -> str:
        target = self.resolve(path)
        if not target.is_dir():
            return f"ERROR: not a directory: {target}"
        self.cwd = target
        return f"working directory is now {target}"

    def tool_list_dir(self, path: str = ".") -> str:
        base = self.resolve(path)
        entries = sorted(
            (e.name + "/" if e.is_dir() else e.name) for e in base.iterdir()
        )
        if not entries:
            return "(empty directory)"
        shown, hidden = entries[:MAX_LIST], entries[MAX_LIST:]
        out = "\n".join(shown)
        if hidden:
            out += f"\n...[{len(hidden)} more entries]"
        return out

    def tool_read_file(self, path: str) -> str:
        target = self.resolve(path)
        return target.read_text(encoding="utf-8", errors="replace")

    def tool_write_file(self, path: str, content: str) -> str:
        target = self.resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"wrote {len(content)} bytes to {target}"

    def tool_find(self, pattern: str, path: str = ".") -> str:
        base = self.resolve(path)
        skip = {".git", ".trash", "__pycache__", ".venv"}
        hits = [p for p in sorted(base.rglob(pattern))
                if not any(part in skip for part in p.parts)]
        if not hits:
            return "no matches"
        shown, rest = hits[:MAX_LIST], hits[MAX_LIST:]
        out = "\n".join(str(p) for p in shown)
        if rest:
            out += f"\n...[{len(rest)} more matches]"
        return out

    def tool_grep(self, pattern: str, path: str = ".") -> str:
        base = self.resolve(path)
        skip = {".git", ".trash", "__pycache__", ".venv"}
        lines = []
        for file in sorted(base.rglob("*")):
            if not file.is_file() or any(part in skip for part in file.parts):
                continue
            try:
                if file.stat().st_size > 1_000_000:
                    continue
                text = file.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for no, line in enumerate(text.splitlines(), 1):
                if pattern in line:
                    lines.append(f"{file}:{no}:{line.strip()}")
                    if len(lines) >= MAX_LIST:
                        return "\n".join(lines) + "\n...[more matches]"
        return "\n".join(lines) if lines else "no matches"

    def tool_cp(self, src: str, dst: str) -> str:
        source, target = self.resolve(src), self.resolve(dst)
        if target.is_dir():
            target = target / source.name
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target, dirs_exist_ok=True)
        else:
            shutil.copy2(source, target)
        return f"copied {source} to {target}"

    def tool_rm(self, path: str) -> str:
        target = self.resolve(path)
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return f"deleted {target}"

    # ----- custom tools --------------------------------------------------
    def trash_index(self) -> dict:
        file = TRASH_DIR / "index.json"
        if file.exists():
            return json.loads(file.read_text(encoding="utf-8"))
        return {}

    def save_trash_index(self, index: dict) -> None:
        TRASH_DIR.mkdir(parents=True, exist_ok=True)
        (TRASH_DIR / "index.json").write_text(
            json.dumps(index, indent=2), encoding="utf-8"
        )

    def tool_safe_delete(self, path: str) -> str:
        target = self.resolve(path)
        if not target.exists():
            return f"ERROR: no such path: {target}"
        TRASH_DIR.mkdir(parents=True, exist_ok=True)
        trash_name = time.strftime("%Y%m%d-%H%M%S") + "-" + target.name
        while (TRASH_DIR / trash_name).exists():  # never collide in .trash
            trash_name += "-"
        shutil.move(str(target), str(TRASH_DIR / trash_name))
        index = self.trash_index()
        index[trash_name] = str(target)
        self.save_trash_index(index)
        return f"moved {target} to {TRASH_DIR / trash_name} (name: {trash_name})"

    def tool_restore(self, name: str) -> str:
        index = self.trash_index()
        matches = [k for k in index if name in k]
        if not matches:
            return f"ERROR: nothing in .trash matches {name!r}. Known: {list(index)}"
        if len(matches) > 1:
            return f"ERROR: ambiguous name, matches: {matches}"
        trash_name = matches[0]
        original = Path(index[trash_name])
        dest = original
        counter = 1
        while dest.exists():  # restore without overwriting
            dest = original.with_name(f"{original.stem}-{counter}{original.suffix}")
            counter += 1
        shutil.move(str(TRASH_DIR / trash_name), str(dest))
        del index[trash_name]
        self.save_trash_index(index)
        moved = "" if dest == original else f" (original existed, restored as {dest})"
        return f"restored {trash_name} to {dest}{moved}"


def main() -> None:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        sys.exit("Set GEMINI_API_KEY before running the agent.")

    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    harness = Harness()
    client = genai.Client(api_key=api_key)
    chat = client.chats.create(
        model=model,
        config=types.GenerateContentConfig(
            system_instruction=harness.system_prompt(),
            tools=harness.tools(),
        ),
    )

    print(f"agent ready (model: {model}). Type 'exit' to quit.")
    while True:
        try:
            prompt = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not prompt:
            continue
        if prompt.lower() == "exit":
            break

        try:
            response = chat.send_message(prompt)
            steps = 0
            while response.function_calls and steps < MAX_TOOL_STEPS:
                steps += 1
                replies = []
                for call in response.function_calls:
                    args = ", ".join(f"{k}={v!r}" for k, v in dict(call.args or {}).items())
                    print(f"  tool> {call.name}({args})")
                    result = harness.run(call)
                    print(f"  -> {result.splitlines()[0] if result else '(no output)'}")
                    replies.append(types.Part(function_response=types.FunctionResponse(
                        name=call.name,
                        response={"result": result},
                        id=getattr(call, "id", None),
                    )))
                response = chat.send_message(replies)
        except Exception as exc:
            print(f"\nagent> ERROR talking to Gemini: {exc}")
            continue

        if response.function_calls:  # ran out of tool steps
            print("\nagent> (stopped after the tool-step limit)")
        else:
            try:
                print(f"\nagent> {response.text or '(no text)'}")
            except ValueError:
                print("\nagent> (no text)")


if __name__ == "__main__":
    main()
