#!/usr/bin/env python3
"""
Coding Agent CLI — Project Lifecycle Edition

Usage:
    coder                              # Interactive mode
    coder "build a todo API"           # One-shot mode
    coder -m qwen3.5:9b                # Use a different model
    coder --debug                      # Show raw model output

Project Lifecycle Commands (inside interactive mode):
    /new <name>       Start a new project (begins at Phase 1: MVP)
    /open <name>      Open an existing project
    /phase            Show current phase and advance when ready
    /phase <1-4>      Jump to a specific phase
    /patch <request>  Apply a targeted change (Phase 3)
    /upgrade          Run Phase 4 upgrade on current project
    /journal          View the current project's journal
    /projects         List all projects
"""

import argparse
import json
import os
import re
import sys

from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import HTML

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import requests

from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.table import Table
from rich.rule import Rule
from rich.markdown import Markdown
from rich import box

from codeagent import __version__, __app_name__
from codeagent.config import (
    OLLAMA_BASE_URL, DEFAULT_MODEL, SYSTEM_PROMPT,
    TEMPERATURE, TOP_P, MAX_CONTEXT, MAX_PREDICT, MAX_TURNS,
    COMPRESS_AFTER_TURNS, KEEP_RECENT_TURNS,
)
from codeagent.tools import dispatch_tool, TOOL_DESCRIPTIONS, set_workspace, get_workspace, clear_cache
from codeagent.project_manager import ProjectManager, PHASES

console = Console()
THINK_PATTERN = re.compile(r"<think>.*?</think>", re.DOTALL)
DEBUG = False

# ── Active project state ───────────────────────────────────────────
_project_manager: ProjectManager = None
_active_state = None
_active_journal = None
_patch_request: str = None


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Context Compression
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def compress_history(history: list[dict]) -> list[dict]:
    """
    When history grows long, summarize old tool results to save context space.
    Always keeps the system message and the most recent N turn-pairs verbatim.
    """
    system_msgs = [m for m in history if m["role"] == "system"]
    non_system = [m for m in history if m["role"] != "system"]

    # Each "turn" = user message + assistant response + tool results
    # Keep recent turns untouched
    keep = KEEP_RECENT_TURNS * 3  # rough messages per turn
    if len(non_system) <= keep + COMPRESS_AFTER_TURNS:
        return history

    old_msgs = non_system[:-keep]
    recent_msgs = non_system[-keep:]

    # Summarize old tool results into one context note
    summary_parts = []
    files_written = []
    for msg in old_msgs:
        if msg["role"] == "tool":
            try:
                result = json.loads(msg["content"])
                if result.get("success") and result.get("path"):
                    files_written.append(result["path"])
                elif result.get("success") and result.get("stdout"):
                    summary_parts.append(f"Code ran OK: {result['stdout'][:80]}")
            except Exception:
                pass
        elif msg["role"] == "assistant":
            text = (msg.get("content") or "")[:120].replace("\n", " ")
            if text:
                summary_parts.append(f"Agent: {text}")

    summary_lines = ["[Context compressed — earlier session summary:]"]
    if files_written:
        summary_lines.append(f"Files written: {', '.join(set(files_written))}")
    summary_lines.extend(summary_parts[:5])

    summary_msg = {"role": "user", "content": "\n".join(summary_lines)}
    placeholder = {"role": "assistant", "content": "[Acknowledged — continuing from compressed context.]"}

    return system_msgs + [summary_msg, placeholder] + recent_msgs


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  System Prompt Builder
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def build_system_prompt() -> str:
    """Build the system prompt — inject project context if a project is active."""
    global _active_state, _active_journal, _patch_request, _project_manager

    if _active_state is None or _active_journal is None:
        return SYSTEM_PROMPT

    return _project_manager.get_phase_prompt(
        base_prompt=SYSTEM_PROMPT,
        project_name=_active_state.name,
        state=_active_state,
        journal=_active_journal,
        patch_request=_patch_request,
    )


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Ollama Tool Definitions (unchanged)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

OLLAMA_TOOLS = [
    {"type": "function", "function": {"name": "run_code", "description": "Execute code in a given language and return stdout/stderr.", "parameters": {"type": "object", "properties": {"language": {"type": "string", "enum": ["python", "javascript", "bash", "powershell"]}, "code": {"type": "string"}}, "required": ["language", "code"]}}},
    {"type": "function", "function": {"name": "write_file", "description": "Write full content to a file on disk. Always write the COMPLETE file, never partial.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}}},
    {"type": "function", "function": {"name": "read_file", "description": "Read and return a file's contents.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "list_directory", "description": "List files and subdirectories at a path.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": []}}},
    {"type": "function", "function": {"name": "search_web", "description": "Search the web for documentation or solutions.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "install_package", "description": "Install a package via pip, npm, or cargo.", "parameters": {"type": "object", "properties": {"manager": {"type": "string", "enum": ["pip", "npm", "cargo"]}, "package": {"type": "string"}}, "required": ["manager", "package"]}}},
]


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Ollama API
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def check_ollama() -> tuple[bool, list[str] | str]:
    try:
        r = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=15)
        r.raise_for_status()
        models = [m["name"] for m in r.json().get("models", [])]
        return True, models
    except requests.ConnectionError:
        return False, "Cannot connect to Ollama — is it running? (ollama serve)"
    except Exception as e:
        return False, str(e)


def stream_chat(messages: list[dict], model: str) -> tuple[str, list[dict]]:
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
        # Increase the read timeout (or set to None) so that large context processing
        # doesn't trigger a ReadTimeout error on slow hardware.
        resp = requests.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload, stream=True, timeout=None)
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
        console.print(f"\n[dim]  [debug] {len(full_text)} chars, {len(tool_calls)} tool calls[/dim]")
        for tc in tool_calls:
            console.print(f"[dim]  [debug]   → {tc['tool']}({list(tc['input'].keys())})[/dim]")

    return full_text, tool_calls


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Tool Display & Execution
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def display_tool_result(tool_name: str, tool_input: dict, result: dict):
    cached_tag = " [dim](cached)[/dim]" if result.get("_cached") else ""

    if tool_name == "run_code":
        lang = tool_input.get("language", "?")
        title = f"🔧 run_code ({lang})"
        input_display = tool_input.get("code", "")[:120] + ("…" if len(tool_input.get("code", "")) > 120 else "")
    elif tool_name == "write_file":
        title = f"🔧 write_file → {tool_input.get('path', '?')}"
        input_display = f"{result.get('bytes_written', '?')} bytes written"
    elif tool_name == "read_file":
        title = f"🔧 read_file ← {tool_input.get('path', '?')}{cached_tag}"
        input_display = f"{result.get('lines', '?')} lines"
    elif tool_name == "list_directory":
        title = f"🔧 list_directory → {tool_input.get('path', '.')}{cached_tag}"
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
            body_lines.append(f"  • [bold]{r['title']}[/bold]\n    {r['url']}\n    [dim]{r['snippet'][:120]}[/dim]")

    console.print(Panel("\n".join(body_lines), title=f"{title}  [{status}]", border_style=border, padding=(0, 1), expand=False))


def execute_tool_calls(calls: list[dict]) -> list[dict]:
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
#  Agent Loop
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def clean_for_display(text: str) -> str:
    return THINK_PATTERN.sub("", text).strip()


def agent_turn(history: list[dict], model: str) -> str:
    raw_text = ""
    for turn in range(MAX_TURNS):
        # Compress history if it's getting long
        history[:] = compress_history(history)

        # Rebuild system prompt with fresh project context each turn
        if history and history[0]["role"] == "system":
            history[0]["content"] = build_system_prompt()

        console.print(Rule(f"[dim]Agent (turn {turn + 1}/{MAX_TURNS})[/dim]", style="dim"))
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
#  Project Lifecycle Commands
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def cmd_new_project(name: str, history: list[dict], model: str) -> list[dict]:
    global _active_state, _active_journal, _patch_request

    state, journal = _project_manager.create_project(name)
    _active_state = state
    _active_journal = journal
    _patch_request = None
    clear_cache()

    phase_name = PHASES[state.current_phase]
    console.print(Panel(
        f"[bold green]✓ Project '{name}' created[/bold green]\n"
        f"[dim]Phase: [bold]{state.current_phase} — {phase_name}[/bold][/dim]\n"
        f"[dim]Journal: project.journal.md[/dim]\n\n"
        f"[yellow]The agent will now build an MVP scaffold for this project.[/yellow]\n"
        f"[dim]It will create ALL files as stubs, then you advance to Phase 2 to implement them.[/dim]",
        border_style="green",
        title="🚀 New Project",
    ))

    # Kick off Phase 1 automatically
    history = [{"role": "system", "content": build_system_prompt()}]
    history.append({
        "role": "user",
        "content": (
            f"Start Phase 1 — MVP for project '{name}'.\n"
            f"Create a complete project scaffold: plan ALL components, create ALL files as stubs, "
            f"write the project.journal.md with an overview of what we're building and each component's purpose. "
            f"Project description: {name}"
        )
    })
    agent_turn(history, model)
    return history


def cmd_open_project(name: str, history: list[dict]) -> list[dict]:
    global _active_state, _active_journal, _patch_request

    state, journal = _project_manager.load_project(name)
    if state is None:
        console.print(f"[red]✗ Project '{name}' not found.[/red]")
        return history

    _active_state = state
    _active_journal = journal
    _patch_request = None
    clear_cache()

    phase_name = PHASES[state.current_phase]
    console.print(Panel(
        f"[bold cyan]✓ Project '{name}' opened[/bold cyan]\n"
        f"[dim]{state.summary()}[/dim]",
        border_style="cyan",
        title="📂 Project Opened",
    ))
    return [{"role": "system", "content": build_system_prompt()}]


def cmd_advance_phase(history: list[dict], model: str, target_phase: int = None) -> list[dict]:
    global _active_state, _patch_request

    if _active_state is None:
        console.print("[yellow]No active project. Use /new <name> or /open <name>.[/yellow]")
        return history

    if target_phase:
        _active_state.set_phase(target_phase)
    else:
        _active_state.advance_phase()

    _patch_request = None
    clear_cache()

    phase = _active_state.current_phase
    phase_name = PHASES[phase]

    console.print(Panel(
        f"[bold yellow]→ Advancing to Phase {phase} — {phase_name}[/bold yellow]\n"
        f"[dim]{_active_state.summary()}[/dim]",
        border_style="yellow",
        title="📍 Phase Transition",
    ))

    history = [{"role": "system", "content": build_system_prompt()}]
    history.append({
        "role": "user",
        "content": f"Begin Phase {phase} — {phase_name}. Read the journal first, then proceed according to the phase rules."
    })
    agent_turn(history, model)
    return history


def cmd_patch(request: str, history: list[dict], model: str) -> list[dict]:
    global _active_state, _patch_request

    if _active_state is None:
        console.print("[yellow]No active project. Use /new or /open first.[/yellow]")
        return history

    _patch_request = request
    _active_state.set_phase(3)
    clear_cache()

    console.print(Panel(
        f"[bold magenta]🔧 Patch Request[/bold magenta]\n"
        f"[dim]{request}[/dim]\n\n"
        f"[dim]Phase 3 activated — surgical change mode.[/dim]",
        border_style="magenta",
        title="🩹 Patch",
    ))

    history = [{"role": "system", "content": build_system_prompt()}]
    history.append({
        "role": "user",
        "content": f"Apply this patch to the project: {request}"
    })
    agent_turn(history, model)
    return history


def cmd_upgrade(history: list[dict], model: str) -> list[dict]:
    global _active_state

    if _active_state is None:
        console.print("[yellow]No active project.[/yellow]")
        return history

    _active_state.set_phase(4)
    clear_cache()

    console.print(Panel(
        "[bold bright_yellow]⬆ Phase 4 — Upgrade[/bold bright_yellow]\n"
        "[dim]Adding types, docs, tests, error handling, README.[/dim]",
        border_style="bright_yellow",
        title="🏆 Upgrade",
    ))

    history = [{"role": "system", "content": build_system_prompt()}]
    history.append({
        "role": "user",
        "content": "Begin Phase 4 — Upgrade. Read the journal first to understand known issues, then upgrade everything."
    })
    agent_turn(history, model)
    return history


def cmd_show_journal(history: list[dict]) -> list[dict]:
    global _active_journal

    if _active_journal is None:
        console.print("[yellow]No active project.[/yellow]")
        return history

    content = _active_journal.read()
    console.print(Markdown(content))
    return history


def cmd_list_projects() -> None:
    if _project_manager is None:
        return

    projects = _project_manager.list_projects()
    if not projects:
        console.print("[dim]No projects found in workspace.[/dim]")
        return

    table = Table(title="Projects", box=box.ROUNDED, border_style="cyan")
    table.add_column("Name", style="bold")
    table.add_column("Phase", style="yellow")
    table.add_column("Completed", style="dim")
    table.add_column("Last Updated", style="dim")

    for p in projects:
        completed = ", ".join(PHASES[ph] for ph in p["completed"]) or "—"
        table.add_row(
            p["name"],
            f"{p['phase']} — {p['phase_name']}",
            completed,
            p["last_updated"][:16] if p["last_updated"] != "?" else "?",
        )
    console.print(table)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  CLI Interface
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def print_banner(model: str):
    workspace = get_workspace()
    active = f"[bold]{_project_manager.active_project}[/bold]" if (_project_manager and _project_manager.active_project) else "[dim]none[/dim]"
    console.print()
    
    ascii_art = r"""
  ░██████                    ░██                     
 ░██   ░██                   ░██                     
░██         ░███████   ░████████  ░███████  ░██░████ 
░██        ░██    ░██ ░██    ░██ ░██    ░██ ░███     
░██        ░██    ░██ ░██    ░██ ░█████████ ░██      
 ░██   ░██ ░██    ░██ ░██   ░███ ░██        ░██      
  ░██████   ░███████   ░█████░██  ░███████  ░██      
"""
    console.print(f"[bold bright_cyan]{ascii_art}[/bold bright_cyan]")
    
    console.print(Panel(
        Text.from_markup(
            f"[bold bright_cyan]🤖  Coding Agent[/bold bright_cyan] [dim]v{__version__}[/dim]\n"
            "[dim]Local AI coding assistant — Project Lifecycle Edition[/dim]\n"
            f"[dim]Model: [bold]{model}[/bold] • Context: {MAX_CONTEXT} tokens[/dim]\n"
            f"[dim]Workspace: [bold]{workspace}[/bold][/dim]\n"
            f"[dim]Active Project: {active}[/dim]"
        ),
        border_style="bright_cyan",
        padding=(1, 2),
        expand=False,
    ))
    console.print("[dim]  Type [bold]/help[/bold] to see all available commands.[/dim]\n")


def handle_slash_command(cmd: str, history: list[dict], model: str) -> tuple[list[dict], str]:
    parts = cmd.strip().split(maxsplit=1)
    command = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if command in ("/quit", "/exit", "/q"):
        console.print("[dim]Goodbye! 👋[/dim]")
        sys.exit(0)

    elif command in ("/help", "/h", "/?"):
        table = Table(title="Available Commands", box=box.ROUNDED, border_style="cyan")
        table.add_column("Command", style="bold green")
        table.add_column("Description", style="dim")
        table.add_row("/new <name>", "Start a new project (begins Phase 1)")
        table.add_row("/open <name>", "Open an existing project")
        table.add_row("/projects", "List all projects in the workspace")
        table.add_row("/phase [1-4]", "Show current phase or advance/jump to a specific phase")
        table.add_row("/patch <desc>", "Apply a targeted surgical change (Phase 3)")
        table.add_row("/upgrade", "Run Phase 4 upgrade on the current project")
        table.add_row("/journal", "View the current project's journal")
        table.add_row("/model [name]", "Switch models or show current model status")
        table.add_row("/history", "Show conversation history")
        table.add_row("/clear", "Clear history and tool cache")
        table.add_row("/help", "Show this help menu")
        table.add_row("/exit, /quit", "Exit the application")
        
        console.print(table)
        console.print()
        return history, model

    elif command == "/new":
        if not arg:
            console.print("[yellow]Usage: /new <project-name>[/yellow]")
            return history, model
        history = cmd_new_project(arg, history, model)
        return history, model

    elif command == "/open":
        if not arg:
            console.print("[yellow]Usage: /open <project-name>[/yellow]")
            return history, model
        history = cmd_open_project(arg, history)
        return history, model

    elif command == "/phase":
        if arg.isdigit():
            history = cmd_advance_phase(history, model, target_phase=int(arg))
        else:
            if _active_state:
                phase = _active_state.current_phase
                console.print(f"[dim]Current phase: [bold]{phase} — {PHASES[phase]}[/bold][/dim]")
                console.print("[dim]Use /phase <1-4> to jump, or /phase to advance.[/dim]")
            else:
                console.print("[yellow]No active project.[/yellow]")
        return history, model

    elif command == "/patch":
        if not arg:
            console.print("[yellow]Usage: /patch <describe the change>[/yellow]")
            return history, model
        history = cmd_patch(arg, history, model)
        return history, model

    elif command == "/upgrade":
        history = cmd_upgrade(history, model)
        return history, model

    elif command == "/journal":
        history = cmd_show_journal(history)
        return history, model

    elif command == "/projects":
        cmd_list_projects()
        return history, model

    elif command == "/clear":
        clear_cache()
        console.print("[green]✓ History and cache cleared.[/green]")
        return [{"role": "system", "content": build_system_prompt()}], model

    elif command == "/model":
        if not arg:
            console.print(f"[dim]Current model: [bold]{model}[/bold][/dim]")
            ok, models = check_ollama()
            if ok:
                console.print(f"[dim]Available: {', '.join(models)}[/dim]")
        else:
            model = arg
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
    global _project_manager
    parser = argparse.ArgumentParser(prog=__app_name__, description="🤖 Local AI coding agent — Project Lifecycle Edition")
    parser.add_argument("prompt", nargs="?", default=None)
    parser.add_argument("--model", "-m", default=DEFAULT_MODEL)
    parser.add_argument("--project", "-p", default=None, help="Open a project on startup")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--version", "-v", action="version", version=f"{__app_name__} {__version__}")
    args = parser.parse_args()

    global DEBUG
    DEBUG = args.debug
    model = args.model

    projects_dir = os.path.join(os.getcwd(), "projects")
    os.makedirs(projects_dir, exist_ok=True)
    set_workspace(projects_dir)

    _project_manager = ProjectManager(projects_dir)

    # Auto-open project if specified
    if args.project:
        cmd_open_project(args.project, [])

    console.print("[dim]Connecting to Ollama...[/dim]")
    ok, models_or_error = check_ollama()
    if not ok:
        console.print(f"[red bold]✗ {models_or_error}[/red bold]")
        sys.exit(1)
    if model not in models_or_error:
        console.print(f"[yellow]⚠ Model '{model}' not in {models_or_error}[/yellow]")

    if args.prompt:
        history = [
            {"role": "system", "content": build_system_prompt()},
            {"role": "user", "content": args.prompt},
        ]
        try:
            agent_turn(history, model)
        except KeyboardInterrupt:
            console.print("\n[yellow]Interrupted.[/yellow]")
        return

    print_banner(model)
    history = [{"role": "system", "content": build_system_prompt()}]
    session = PromptSession()

    while True:
        # Show phase indicator in prompt if project is active
        if _active_state:
            phase_label = f"[{_active_state.current_phase}:{PHASES[_active_state.current_phase][:3]}] "
        else:
            phase_label = ""

        try:
            prompt_str = HTML(f"<b><ansigreen>{phase_label}You ▸</ansigreen></b> ")
            user_input = session.prompt(prompt_str).strip()
        except KeyboardInterrupt:
            console.print("\n[yellow]⚠ Interrupted.[/yellow]")
            continue
        except EOFError:
            console.print("\n[dim]Goodbye! 👋[/dim]")
            break

        if not user_input:
            continue

        if user_input.startswith("/"):
            history, model = handle_slash_command(user_input, history, model)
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