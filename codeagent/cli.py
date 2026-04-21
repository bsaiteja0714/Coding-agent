#!/usr/bin/env python3
"""
Coding Agent CLI — the main entry point.

Usage:
    coder                          # Interactive mode
    coder "fix the bug in app.py"  # One-shot mode
    coder -m llama3.1:8b           # Use a different model
    coder --debug                  # Show raw model output
"""

import argparse
import json
import os
import re
import sys
import time

# ── Force UTF-8 on Windows ───────────────────────────────────────
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import requests

from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.table import Table
from rich.rule import Rule
from rich import box

from codeagent import __version__, __app_name__
from codeagent.config import (
    OLLAMA_BASE_URL,
    DEFAULT_MODEL,
    SYSTEM_PROMPT,
    TEMPERATURE,
    TOP_P,
    MAX_CONTEXT,
    MAX_PREDICT,
    MAX_TURNS,
)
from codeagent.tools import dispatch_tool, TOOL_DESCRIPTIONS, set_workspace

# ── Globals ───────────────────────────────────────────────────────
console = Console()
THINK_PATTERN = re.compile(r"<think>.*?</think>", re.DOTALL)
DEBUG = False


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Ollama Native Tool Definitions
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

OLLAMA_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "run_code",
            "description": "Execute code in a given language and return stdout/stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "language": {
                        "type": "string",
                        "description": "Programming language",
                        "enum": ["python", "javascript", "bash", "powershell"],
                    },
                    "code": {"type": "string", "description": "Source code to execute"},
                },
                "required": ["language", "code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write content to a file on disk. Creates parent directories.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path"},
                    "content": {"type": "string", "description": "File content to write"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read and return a file's contents.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path to read"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_directory",
            "description": "List files and subdirectories at a path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory path"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Search the web for documentation or solutions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "install_package",
            "description": "Install a package via pip, npm, or cargo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "manager": {
                        "type": "string",
                        "description": "Package manager",
                        "enum": ["pip", "npm", "cargo"],
                    },
                    "package": {"type": "string", "description": "Package name"},
                },
                "required": ["manager", "package"],
            },
        },
    },
]


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Ollama API
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


def check_ollama() -> tuple[bool, list[str] | str]:
    """Check if Ollama is reachable and return available models."""
    try:
        r = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5)
        r.raise_for_status()
        models = [m["name"] for m in r.json().get("models", [])]
        return True, models
    except requests.ConnectionError:
        return False, "Cannot connect to Ollama — is it running? (ollama serve)"
    except Exception as e:
        return False, str(e)


def stream_chat(messages: list[dict], model: str) -> tuple[str, list[dict]]:
    """
    Send messages to Ollama with native tool definitions and stream response.
    Returns (response_text, tool_calls_list).
    """
    payload = {
        "model": model,
        "messages": messages,
        "tools": OLLAMA_TOOLS,
        "stream": True,
        "options": {
            "temperature": TEMPERATURE,
            "num_ctx": MAX_CONTEXT,
            "num_predict": MAX_PREDICT,
            "top_p": TOP_P,
        },
    }

    try:
        resp = requests.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json=payload,
            stream=True,
            timeout=600,
        )
        resp.raise_for_status()
    except requests.ConnectionError:
        console.print("[red]✗ Lost connection to Ollama.[/red]")
        return "", []
    except Exception as e:
        console.print(f"[red]✗ Ollama error: {e}[/red]")
        return "", []

    full_text = ""
    tool_calls = []
    suppress = False
    buf = ""

    console.print()

    for line in resp.iter_lines():
        if not line:
            continue
        try:
            chunk = json.loads(line)
        except json.JSONDecodeError:
            continue

        msg = chunk.get("message", {})
        token = msg.get("content", "")

        # ── Accumulate native tool calls ──
        if msg.get("tool_calls"):
            for tc in msg["tool_calls"]:
                fn = tc.get("function", {})
                name = fn.get("name", "")
                args = fn.get("arguments", {})
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                if name:
                    tool_calls.append({"tool": name, "input": args})

        # ── Stream text (hide <think> blocks) ──
        if token:
            full_text += token
            for char in token:
                buf += char
                if suppress:
                    if buf.endswith("</think>"):
                        suppress = False
                        buf = ""
                else:
                    if buf.endswith("<think>"):
                        flush = buf[:-7]
                        if flush:
                            print(flush, end="", flush=True)
                        buf = ""
                        suppress = True
                    elif len(buf) > 8:
                        safe = buf[:-8]
                        buf = buf[-8:]
                        print(safe, end="", flush=True)

        if chunk.get("done", False):
            if not suppress and buf and "<think>" not in buf:
                print(buf, end="", flush=True)
            break

    print()

    if DEBUG:
        console.print(f"\n[dim]  [debug] Text: {len(full_text)} chars, "
                       f"Tool calls: {len(tool_calls)}[/dim]")
        if tool_calls:
            for tc in tool_calls:
                console.print(f"[dim]  [debug]   → {tc['tool']}({list(tc['input'].keys())})[/dim]")

    return full_text, tool_calls


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Tool display & execution
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


def display_tool_result(tool_name: str, tool_input: dict, result: dict):
    """Pretty-print a tool execution result."""
    if tool_name == "run_code":
        lang = tool_input.get("language", "?")
        code_preview = tool_input.get("code", "")[:120]
        title = f"🔧 run_code ({lang})"
        input_display = code_preview + ("…" if len(tool_input.get("code", "")) > 120 else "")
    elif tool_name == "write_file":
        title = f"🔧 write_file → {tool_input.get('path', '?')}"
        input_display = f"{result.get('bytes_written', '?')} bytes written"
    elif tool_name == "read_file":
        title = f"🔧 read_file ← {tool_input.get('path', '?')}"
        input_display = f"{result.get('lines', '?')} lines"
    elif tool_name == "list_directory":
        title = f"🔧 list_directory → {tool_input.get('path', '.')}"
        input_display = f"{len(result.get('entries', []))} entries"
    elif tool_name == "search_web":
        title = "🔧 search_web"
        input_display = tool_input.get("query", "?")
    elif tool_name == "install_package":
        title = "🔧 install_package"
        input_display = f"{tool_input.get('manager', '?')} install {tool_input.get('package', '?')}"
    else:
        title = f"🔧 {tool_name}"
        input_display = json.dumps(tool_input)[:100]

    success = result.get("success", False)
    border = "green" if success else "red"
    status = "✓ OK" if success else "✗ FAIL"

    body_lines = [f"[dim]{input_display}[/dim]", ""]

    if result.get("stdout"):
        stdout = result["stdout"]
        if len(stdout) > 800:
            stdout = stdout[:400] + "\n  ...(truncated)...\n" + stdout[-400:]
        body_lines.append(f"[green]stdout:[/green]\n{stdout}")
    if result.get("stderr"):
        stderr = result["stderr"]
        if len(stderr) > 800:
            stderr = stderr[:400] + "\n  ...(truncated)...\n" + stderr[-400:]
        body_lines.append(f"[red]stderr:[/red]\n{stderr}")
    if result.get("error"):
        body_lines.append(f"[red]error:[/red] {result['error']}")
    if result.get("content"):
        content = result["content"]
        if len(content) > 1000:
            content = content[:500] + "\n  ...(truncated)...\n" + content[-500:]
        body_lines.append(content)
    if result.get("entries"):
        for e in result["entries"][:30]:
            icon = "📁" if e["type"] == "dir" else "📄"
            size = f"  ({e['size_bytes']}B)" if "size_bytes" in e else ""
            body_lines.append(f"  {icon} {e['name']}{size}")
        if len(result["entries"]) > 30:
            body_lines.append(f"  ... +{len(result['entries'])-30} more")
    if result.get("results"):
        for r in result["results"]:
            body_lines.append(f"  • [bold]{r['title']}[/bold]")
            body_lines.append(f"    {r['url']}")
            body_lines.append(f"    [dim]{r['snippet'][:120]}[/dim]")

    console.print(Panel(
        "\n".join(body_lines),
        title=f"{title}  [{status}]",
        border_style=border,
        padding=(0, 1),
        expand=False,
    ))


def execute_tool_calls(calls: list[dict]) -> list[dict]:
    """Execute tool calls and return results."""
    results = []
    for call in calls:
        tool_name = call["tool"]
        tool_input = call["input"]
        console.print(f"\n[bold cyan]⚙ Executing:[/bold cyan] {tool_name}")
        result = dispatch_tool(tool_name, tool_input)
        display_tool_result(tool_name, tool_input, result)
        results.append({"tool": tool_name, "input": tool_input, "result": result})
    return results


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Agent loop
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


def clean_for_display(text: str) -> str:
    """Remove <think> blocks."""
    return THINK_PATTERN.sub("", text).strip()


def agent_turn(history: list[dict], model: str) -> str:
    """Run the agentic loop — stream, detect tool calls, execute, repeat."""
    raw_text = ""
    for turn in range(MAX_TURNS):
        console.print(Rule(f"[dim]Agent (turn {turn + 1})[/dim]", style="dim"))
        raw_text, tool_calls = stream_chat(history, model)

        if not raw_text and not tool_calls:
            return "[Agent returned empty response]"

        assistant_msg = {"role": "assistant", "content": raw_text}
        if tool_calls:
            assistant_msg["tool_calls"] = [
                {"function": {"name": tc["tool"], "arguments": tc["input"]}}
                for tc in tool_calls
            ]
        history.append(assistant_msg)

        if not tool_calls:
            return clean_for_display(raw_text)

        results = execute_tool_calls(tool_calls)
        for r in results:
            history.append({
                "role": "tool",
                "content": json.dumps(r["result"], indent=2, default=str),
            })

    console.print(f"[yellow]⚠ Reached max turns ({MAX_TURNS}).[/yellow]")
    return clean_for_display(raw_text)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  CLI Interface
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━


def print_banner(model: str):
    """Print startup banner."""
    console.print()
    console.print(Panel(
        Text.from_markup(
            f"[bold bright_cyan]🤖  Coding Agent[/bold bright_cyan] [dim]v{__version__}[/dim]\n"
            "[dim]Local AI coding assistant powered by Ollama[/dim]\n"
            f"[dim]Model: [bold]{model}[/bold] • Context: {MAX_CONTEXT} tokens[/dim]\n"
            f"[dim]Workspace: [bold]{os.getcwd()}[/bold][/dim]"
        ),
        border_style="bright_cyan",
        padding=(1, 2),
        expand=False,
    ))
    table = Table(title="Tools", box=box.ROUNDED, border_style="dim",
                  title_style="bold", show_lines=False, padding=(0, 1))
    table.add_column("Tool", style="cyan", no_wrap=True)
    table.add_column("Description", style="dim")
    for name, desc in TOOL_DESCRIPTIONS.items():
        table.add_row(name, desc)
    console.print(table)
    console.print(
        "[dim]  Commands:  "
        "[bold]/clear[/bold] reset  •  "
        "[bold]/model NAME[/bold] switch  •  "
        "[bold]/history[/bold] show  •  "
        "[bold]/quit[/bold] exit[/dim]\n"
    )


def handle_slash_command(cmd: str, history: list[dict], model: str) -> tuple[list[dict], str]:
    """Handle /commands."""
    parts = cmd.strip().split(maxsplit=1)
    command = parts[0].lower()

    if command in ("/quit", "/exit", "/q"):
        console.print("[dim]Goodbye! 👋[/dim]")
        sys.exit(0)
    elif command == "/clear":
        console.print("[green]✓ History cleared.[/green]")
        return [], model
    elif command == "/model":
        if len(parts) < 2:
            console.print(f"[dim]Current model: [bold]{model}[/bold][/dim]")
            ok, models = check_ollama()
            if ok:
                console.print(f"[dim]Available: {', '.join(models)}[/dim]")
        else:
            model = parts[1].strip()
            console.print(f"[green]✓ Switched to [bold]{model}[/bold][/green]")
        return history, model
    elif command == "/history":
        console.print(f"[dim]{len(history)} messages in history.[/dim]")
        for i, msg in enumerate(history):
            role = msg["role"]
            preview = (msg.get("content", "") or "")[:80].replace("\n", " ")
            console.print(f"  [dim]{i+1}. [{role}] {preview}…[/dim]")
        return history, model
    else:
        console.print(f"[yellow]Unknown command: {command}[/yellow]")
        return history, model


def main():
    """CLI entry point — called by `coder` command."""
    parser = argparse.ArgumentParser(
        prog=__app_name__,
        description="🤖 Local AI coding assistant powered by Ollama",
        epilog="Examples:\n"
               "  coder                          # Interactive mode\n"
               '  coder "fix the bug in app.py"  # One-shot mode\n'
               "  coder -m llama3.1:8b           # Use a specific model\n",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "prompt", nargs="?", default=None,
        help="Optional prompt for one-shot mode (non-interactive)",
    )
    parser.add_argument(
        "--model", "-m", default=DEFAULT_MODEL,
        help=f"Ollama model (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--debug", action="store_true",
        help="Show raw model output for debugging",
    )
    parser.add_argument(
        "--version", "-v", action="version",
        version=f"{__app_name__} {__version__}",
    )
    args = parser.parse_args()

    global DEBUG
    DEBUG = args.debug
    model = args.model

    # Set workspace to current directory
    set_workspace(os.getcwd())

    # ── Check Ollama ──
    console.print("[dim]Connecting to Ollama...[/dim]")
    ok, models_or_error = check_ollama()
    if not ok:
        console.print(f"[red bold]✗ {models_or_error}[/red bold]")
        console.print("[dim]Make sure Ollama is running: ollama serve[/dim]")
        sys.exit(1)

    if model not in models_or_error:
        console.print(
            f"[yellow]⚠ Model '{model}' not found. "
            f"Available: {', '.join(models_or_error)}[/yellow]"
        )

    # ── One-shot mode ──
    if args.prompt:
        history = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": args.prompt},
        ]
        console.print(f"[bold bright_green]Prompt:[/bold bright_green] {args.prompt}")
        try:
            agent_turn(history, model)
        except KeyboardInterrupt:
            console.print("\n[yellow]Interrupted.[/yellow]")
        return

    # ── Interactive mode ──
    print_banner(model)
    history = [{"role": "system", "content": SYSTEM_PROMPT}]

    while True:
        try:
            console.print("[bold bright_green]You ▸[/bold bright_green] ", end="")
            user_input = input().strip()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[dim]Goodbye! 👋[/dim]")
            break

        if not user_input:
            continue

        if user_input.startswith("/"):
            history_msgs = [m for m in history if m["role"] != "system"]
            history_msgs, model = handle_slash_command(user_input, history_msgs, model)
            history = [{"role": "system", "content": SYSTEM_PROMPT}] + history_msgs
            continue

        history.append({"role": "user", "content": user_input})
        try:
            agent_turn(history, model)
        except KeyboardInterrupt:
            console.print("\n[yellow]⚠ Interrupted.[/yellow]")
        except Exception as e:
            console.print(f"[red]✗ Error: {e}[/red]")
            if DEBUG:
                import traceback
                console.print(f"[dim]{traceback.format_exc()}[/dim]")


if __name__ == "__main__":
    main()
