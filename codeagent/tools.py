"""
Tool implementations for the Coding Agent.

Each tool is a function that takes keyword arguments and returns a dict result.
The dispatch_tool() function routes tool calls from the LLM to the right handler.
"""

import subprocess
import os
import sys
import json
import tempfile
from pathlib import Path

# ── Workspace root — resolved at runtime, NOT import time ─────────
# This lets the user run `coder` from ANY directory.
_workspace = None


def get_workspace() -> str:
    """Return the current workspace directory."""
    global _workspace
    if _workspace is None:
        _workspace = os.getcwd()
    return _workspace


def set_workspace(path: str):
    """Override the workspace directory (used by CLI --cwd flag)."""
    global _workspace
    _workspace = os.path.abspath(path)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Tool: run_code
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

LANGUAGE_COMMANDS = {
    "python":     [sys.executable, "-u"],
    "javascript": ["node", "-e"],
    "bash":       ["bash", "-c"],
    "powershell": ["powershell", "-Command"],
}


def run_code(language: str, code: str, timeout: int = 30) -> dict:
    """Execute code in a subprocess and capture output."""
    language = language.lower().strip()

    if language not in LANGUAGE_COMMANDS:
        return {
            "success": False,
            "error": f"Unsupported language '{language}'. "
                     f"Supported: {', '.join(LANGUAGE_COMMANDS)}",
        }

    cmd = LANGUAGE_COMMANDS[language]
    workspace = get_workspace()

    try:
        if language == "python":
            # Write to temp file so tracebacks show real line numbers
            tmp = tempfile.NamedTemporaryFile(
                suffix=".py", delete=False, mode="w", encoding="utf-8"
            )
            tmp.write(code)
            tmp.close()
            proc = subprocess.run(
                cmd + [tmp.name],
                capture_output=True, text=True,
                timeout=timeout, cwd=workspace,
            )
            os.unlink(tmp.name)
        else:
            proc = subprocess.run(
                cmd + [code],
                capture_output=True, text=True,
                timeout=timeout, cwd=workspace,
            )

        return {
            "success": proc.returncode == 0,
            "stdout":  proc.stdout.strip(),
            "stderr":  proc.stderr.strip(),
            "exit_code": proc.returncode,
        }

    except subprocess.TimeoutExpired:
        return {"success": False, "error": f"Execution timed out after {timeout}s"}
    except FileNotFoundError:
        return {"success": False, "error": f"Runtime for '{language}' not found on PATH"}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Tool: write_file
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def write_file(path: str, content: str) -> dict:
    """Write content to a file, creating parent directories if needed."""
    try:
        target = _resolve_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {
            "success": True,
            "path": str(target),
            "bytes_written": len(content.encode("utf-8")),
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Tool: read_file
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def read_file(path: str) -> dict:
    """Read and return the contents of a file."""
    try:
        target = _resolve_path(path)
        if not target.exists():
            return {"success": False, "error": f"File not found: {target}"}
        if not target.is_file():
            return {"success": False, "error": f"Not a file: {target}"}

        content = target.read_text(encoding="utf-8", errors="replace")
        lines = content.count("\n") + (1 if content else 0)
        return {"success": True, "content": content, "lines": lines}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Tool: list_directory
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def list_directory(path: str = ".") -> dict:
    """List files and directories at the given path."""
    try:
        target = _resolve_path(path)
        if not target.exists():
            return {"success": False, "error": f"Path not found: {target}"}
        if not target.is_dir():
            return {"success": False, "error": f"Not a directory: {target}"}

        entries = []
        for item in sorted(target.iterdir()):
            entry = {"name": item.name, "type": "dir" if item.is_dir() else "file"}
            if item.is_file():
                entry["size_bytes"] = item.stat().st_size
            entries.append(entry)

        return {"success": True, "path": str(target), "entries": entries}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Tool: search_web
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def search_web(query: str) -> dict:
    """Search the web using DuckDuckGo (no API key required)."""
    try:
        from duckduckgo_search import DDGS
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=5))
        return {
            "success": True,
            "results": [
                {"title": r["title"], "url": r["href"], "snippet": r["body"]}
                for r in results
            ],
        }
    except ImportError:
        return {
            "success": False,
            "error": "Web search unavailable. Install: pip install duckduckgo-search",
        }
    except Exception as e:
        return {"success": False, "error": f"Search failed: {e}"}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Tool: install_package
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

MANAGER_COMMANDS = {
    "pip":   [sys.executable, "-m", "pip", "install"],
    "npm":   ["npm", "install"],
    "cargo": ["cargo", "add"],
}


def install_package(manager: str, package: str) -> dict:
    """Install a package using the specified package manager."""
    manager = manager.lower().strip()
    if manager not in MANAGER_COMMANDS:
        return {
            "success": False,
            "error": f"Unsupported manager '{manager}'. "
                     f"Supported: {', '.join(MANAGER_COMMANDS)}",
        }
    try:
        proc = subprocess.run(
            MANAGER_COMMANDS[manager] + [package],
            capture_output=True, text=True,
            timeout=120, cwd=get_workspace(),
        )
        return {
            "success": proc.returncode == 0,
            "stdout": proc.stdout.strip()[-500:],
            "stderr": proc.stderr.strip()[-500:],
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Installation timed out (120s)"}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Tool Registry & Dispatcher
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

TOOL_REGISTRY = {
    "run_code":        run_code,
    "write_file":      write_file,
    "read_file":       read_file,
    "list_directory":  list_directory,
    "search_web":      search_web,
    "install_package": install_package,
}

TOOL_DESCRIPTIONS = {
    "run_code":        "Execute Python / JS / Bash / PowerShell code",
    "write_file":      "Create or overwrite files on disk",
    "read_file":       "Read file contents",
    "list_directory":  "List directory entries",
    "search_web":      "Search the web via DuckDuckGo",
    "install_package": "Install packages (pip / npm / cargo)",
}


def dispatch_tool(tool_name: str, tool_input: dict) -> dict:
    """Route a tool call to the correct handler."""
    handler = TOOL_REGISTRY.get(tool_name)
    if handler is None:
        return {
            "success": False,
            "error": f"Unknown tool '{tool_name}'. "
                     f"Available: {', '.join(TOOL_REGISTRY)}",
        }
    try:
        return handler(**tool_input)
    except TypeError as e:
        return {"success": False, "error": f"Bad params for '{tool_name}': {e}"}
    except Exception as e:
        return {"success": False, "error": f"Tool '{tool_name}' crashed: {e}"}


# ── Helpers ────────────────────────────────────────────────────────

def _resolve_path(path: str) -> Path:
    """Resolve a path relative to the workspace, or keep absolute."""
    p = Path(path)
    if p.is_absolute():
        return p
    return Path(get_workspace()) / p
