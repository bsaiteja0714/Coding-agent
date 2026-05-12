"""
Tool implementations for the Coding Agent.

Each tool is a function that takes keyword arguments and returns a dict result.
The dispatch_tool() function routes tool calls from the LLM to the right handler.

NEW: Tool result caching for read_file and list_directory.
     Cache is invalidated when write_file touches the same path.
"""

import subprocess
import os
import sys
import json
import tempfile
from pathlib import Path

# ── Workspace root — resolved at runtime, NOT import time ─────────
_workspace = None
_CODEAGENT_DIR = Path(__file__).resolve().parent

# ── Tool Result Cache ─────────────────────────────────────────────
# Caches read_file and list_directory results within a session.
# Invalidated automatically when write_file is called on the same path.
_tool_cache: dict = {}
_cache_enabled: bool = True


def enable_cache(enabled: bool):
    global _cache_enabled
    _cache_enabled = enabled


def clear_cache():
    global _tool_cache
    _tool_cache = {}


def _cache_key(tool_name: str, tool_input: dict) -> str:
    return f"{tool_name}:{json.dumps(tool_input, sort_keys=True)}"


def _invalidate_path(path: str):
    """Remove any cached reads for a path that was just written."""
    resolved = str(_resolve_path(path))
    keys_to_delete = [
        k for k in _tool_cache
        if resolved in k
    ]
    for k in keys_to_delete:
        del _tool_cache[k]


# ── Workspace ─────────────────────────────────────────────────────

def get_workspace() -> str:
    global _workspace
    if _workspace is None:
        _workspace = os.getcwd()
    return _workspace


def set_workspace(path: str):
    global _workspace
    _workspace = os.path.abspath(path)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Sandbox / Guardrails
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

BLOCKED_EXTENSIONS = {
    ".exe", ".dll", ".sys", ".bat", ".cmd", ".msi", ".scr", ".com", ".ps1",
}

BLOCKED_FILENAMES = {
    "pyproject.toml", "setup.py", "setup.cfg",
    ".gitignore", ".env", ".env.local",
}

MAX_WRITE_BYTES = 10 * 1024 * 1024  # 10 MB


def _resolve_path(path: str) -> Path:
    workspace = Path(get_workspace()).resolve()
    p = Path(path)
    resolved = p.resolve() if p.is_absolute() else (workspace / p).resolve()

    try:
        resolved.relative_to(workspace)
    except ValueError:
        raise PermissionError(
            f"🚫 Access denied: '{path}' is outside the workspace '{workspace}'."
        )

    try:
        resolved.relative_to(_CODEAGENT_DIR)
        raise PermissionError(
            f"🚫 Access denied: '{path}' is inside the codeagent source directory."
        )
    except ValueError:
        pass

    return resolved


def _check_write_guards(path: str, content: str | None = None) -> Path:
    resolved = _resolve_path(path)

    if resolved.suffix.lower() in BLOCKED_EXTENSIONS:
        raise PermissionError(f"🚫 Write denied: extension '{resolved.suffix}' is blocked.")

    if resolved.name.lower() in {f.lower() for f in BLOCKED_FILENAMES}:
        raise PermissionError(f"🚫 Write denied: '{resolved.name}' is a protected filename.")

    if content is not None:
        size = len(content.encode("utf-8"))
        if size > MAX_WRITE_BYTES:
            raise PermissionError(f"🚫 Write denied: {size:,} bytes exceeds {MAX_WRITE_BYTES:,} byte limit.")

    return resolved


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#  Tools
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

LANGUAGE_COMMANDS = {
    "python":     [sys.executable, "-u"],
    "javascript": ["node", "-e"],
    "bash":       ["bash", "-c"],
    "powershell": ["powershell", "-Command"],
}


def run_code(language: str, code: str, timeout: int = 30) -> dict:
    language = language.lower().strip()
    if language not in LANGUAGE_COMMANDS:
        return {"success": False, "error": f"Unsupported language '{language}'."}

    cmd = LANGUAGE_COMMANDS[language]
    workspace = get_workspace()

    try:
        if language == "python":
            tmp = tempfile.NamedTemporaryFile(suffix=".py", delete=False, mode="w", encoding="utf-8")
            tmp.write(code)
            tmp.close()
            proc = subprocess.run(cmd + [tmp.name], capture_output=True, text=True, timeout=timeout, cwd=workspace)
            os.unlink(tmp.name)
        else:
            proc = subprocess.run(cmd + [code], capture_output=True, text=True, timeout=timeout, cwd=workspace)

        return {
            "success": proc.returncode == 0,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
            "exit_code": proc.returncode,
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "error": f"Timed out after {timeout}s"}
    except FileNotFoundError:
        return {"success": False, "error": f"Runtime for '{language}' not found on PATH"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def write_file(path: str, content: str) -> dict:
    try:
        target = _check_write_guards(path, content)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        # Invalidate any cached reads of this file
        _invalidate_path(path)
        return {"success": True, "path": str(target), "bytes_written": len(content.encode("utf-8"))}
    except PermissionError as e:
        return {"success": False, "error": str(e)}
    except Exception as e:
        return {"success": False, "error": str(e)}


def read_file(path: str) -> dict:
    try:
        target = _resolve_path(path)
        if not target.exists():
            return {"success": False, "error": f"File not found: {target}"}
        if not target.is_file():
            return {"success": False, "error": f"Not a file: {target}"}
        content = target.read_text(encoding="utf-8", errors="replace")
        lines = content.count("\n") + (1 if content else 0)
        return {"success": True, "content": content, "lines": lines}
    except PermissionError as e:
        return {"success": False, "error": str(e)}
    except Exception as e:
        return {"success": False, "error": str(e)}


def list_directory(path: str = ".") -> dict:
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
    except PermissionError as e:
        return {"success": False, "error": str(e)}
    except Exception as e:
        return {"success": False, "error": str(e)}


def search_web(query: str) -> dict:
    try:
        from duckduckgo_search import DDGS
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=5))
        return {
            "success": True,
            "results": [{"title": r["title"], "url": r["href"], "snippet": r["body"]} for r in results],
        }
    except ImportError:
        return {"success": False, "error": "Install: pip install duckduckgo-search"}
    except Exception as e:
        return {"success": False, "error": f"Search failed: {e}"}


MANAGER_COMMANDS = {
    "pip":   [sys.executable, "-m", "pip", "install"],
    "npm":   ["npm", "install"],
    "cargo": ["cargo", "add"],
}


def install_package(manager: str, package: str) -> dict:
    manager = manager.lower().strip()
    if manager not in MANAGER_COMMANDS:
        return {"success": False, "error": f"Unsupported manager '{manager}'."}
    try:
        proc = subprocess.run(
            MANAGER_COMMANDS[manager] + [package],
            capture_output=True, text=True, timeout=120, cwd=get_workspace(),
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


# ── Registry & Dispatcher ──────────────────────────────────────────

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
    "write_file":      "Create or overwrite files on disk (sandboxed)",
    "read_file":       "Read file contents (cached within session)",
    "list_directory":  "List directory entries (cached within session)",
    "search_web":      "Search the web via DuckDuckGo",
    "install_package": "Install packages (pip / npm / cargo)",
}

# Tools whose results are safe to cache
_CACHEABLE_TOOLS = {"read_file", "list_directory"}


def dispatch_tool(tool_name: str, tool_input: dict) -> dict:
    """Route a tool call to the correct handler, with caching for read ops."""
    handler = TOOL_REGISTRY.get(tool_name)
    if handler is None:
        return {"success": False, "error": f"Unknown tool '{tool_name}'. Available: {', '.join(TOOL_REGISTRY)}"}

    # ── Cache check for read operations ──
    if _cache_enabled and tool_name in _CACHEABLE_TOOLS:
        key = _cache_key(tool_name, tool_input)
        if key in _tool_cache:
            cached = dict(_tool_cache[key])
            cached["_cached"] = True
            return cached

    try:
        result = handler(**tool_input)
    except PermissionError as e:
        return {"success": False, "error": str(e)}
    except TypeError as e:
        return {"success": False, "error": f"Bad params for '{tool_name}': {e}"}
    except Exception as e:
        return {"success": False, "error": f"Tool '{tool_name}' crashed: {e}"}

    # ── Store successful reads in cache ──
    if _cache_enabled and tool_name in _CACHEABLE_TOOLS and result.get("success"):
        _tool_cache[_cache_key(tool_name, tool_input)] = result

    return result