# 🤖 Coder — Local AI Coding Agent

A fully local AI coding assistant powered by [Ollama](https://ollama.com). Run `coder` from any directory — just like `claude` — and get an AI that can **write files, execute code, search the web, and install packages** autonomously.

**Zero cloud dependencies. Your code never leaves your machine.**

---

## ✨ Features

- **CLI Tool** — Install once, use `coder` from any directory, just like `claude` or `gh`
- **Interactive & One-shot Modes** — Chat interactively or pass a prompt directly
- **Agentic Loop** — AI calls tools, reads results, and keeps going until the job is done
- **Native Tool Calling** — Uses Ollama's built-in function-calling API for reliability
- **6 Built-in Tools** — Run code, read/write files, list directories, search the web, install packages
- **Streaming Output** — Responses stream token-by-token in real-time
- **Thinking Suppression** — Models with `<think>` blocks (Qwen3) have reasoning hidden automatically
- **Premium CLI** — Rich-powered interface with colored panels, tables, and status indicators
- **Multi-Model** — Switch between any Ollama model on the fly
- **Debug Mode** — Inspect raw model output with `--debug`

---

## 📋 Prerequisites

1. **Python 3.10+** — [Download](https://www.python.org/downloads/)
2. **Ollama** — [Download & Install](https://ollama.com/download)
3. **A model** — e.g. `ollama pull qwen3.5:9b`

---

## 🚀 Installation

```bash
# Clone the project
git clone https://github.com/yourusername/coding-agent.git
cd coding-agent

# Create a virtual environment (recommended)
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS/Linux

# Install the package (with web search support)
pip install -e ".[all]"

# Verify it works
coder --version
# → coder 1.0.0
```

### Make it available globally

Add the venv Scripts folder to your system PATH so `coder` works from any terminal:

**Windows (PowerShell — one-time setup):**
```powershell
# Add to your user PATH permanently (Run this from inside the project directory)
$venvPath = "$PWD\.venv\Scripts"
$currentPath = [Environment]::GetEnvironmentVariable("Path", "User")
[Environment]::SetEnvironmentVariable("Path", "$currentPath;$venvPath", "User")
```

Then **restart your terminal**. Now `coder` works from anywhere:

```bash
C:\Users\you\some-project> coder
# 🤖 Coding Agent starts in C:\Users\you\some-project
```

---

## 🎮 Usage

### Interactive mode (like Claude Code)

```bash
coder
```

You'll get a prompt. Type your task, the agent handles the rest:

```
You ▸ Create a REST API with Flask that has CRUD for users
```

### One-shot mode

```bash
coder "fix the bug in app.py"
coder "write unit tests for utils.py"
coder "create a Dockerfile for this project"
```

The agent runs, does the work, and exits.

### Use a different model

```bash
coder -m gemma4:latest
coder -m llama3.1:8b
coder --model qwen2.5-coder:7b
```

### Debug mode

```bash
coder --debug
```

### All options

```
usage: coder [-h] [--model MODEL] [--debug] [--version] [prompt]

🤖 Local AI coding assistant powered by Ollama

positional arguments:
  prompt                Optional prompt for one-shot mode

options:
  -h, --help            show this help message and exit
  --model MODEL, -m MODEL
                        Ollama model (default: qwen3.5:9b)
  --debug               Show raw model output for debugging
  --version, -v         show program's version number and exit
```

### Slash commands (inside interactive mode)

| Command | Action |
|---------|--------|
| `/clear` | Reset conversation history |
| `/model NAME` | Switch to a different model |
| `/model` | Show current model + available models |
| `/history` | Show conversation turns |
| `/quit` | Exit |

---

## 🏗️ Project Structure

```
coding-agent/
├── pyproject.toml          # Package config — defines the `coder` CLI command
├── README.md
│
├── codeagent/              # Python package
│   ├── __init__.py         # Version & app name
│   ├── __main__.py         # python -m codeagent support
│   ├── cli.py              # Main CLI — streaming, agentic loop, UI
│   ├── config.py           # Ollama settings, model params, system prompt
│   └── tools.py            # 6 tool implementations + dispatcher + sandbox
│
└── projects/               # 🔒 Sandboxed workspace (auto-created)
    ├── my-app/             # Agent-generated projects go here
    └── another-project/
```

---

## ⚙️ How It Works

```
  You type:  coder "write a fibonacci function and test it"
                │
                ▼
  ┌──────────────────────┐
  │    Ollama API        │ ◄── Tool schemas passed in `tools` param
  │  (local LLM model)  │
  └──────────┬───────────┘
             │
             │  Response includes:
             │  • Text (streamed to terminal)
             │  • tool_calls (native API)
             │
             ▼
  ┌──────────────────────┐
  │   Tool Engine        │
  │                      │
  │  • run_code          │──▶ Executes Python/JS/Bash/PowerShell
  │  • write_file        │──▶ Creates/writes files
  │  • read_file         │──▶ Reads file contents
  │  • list_directory    │──▶ Lists directory entries
  │  • search_web        │──▶ DuckDuckGo search
  │  • install_package   │──▶ pip/npm/cargo install
  └──────────┬───────────┘
             │
             │  Results fed back as
             │  role: "tool" messages
             │
             ▼
  ┌──────────────────────┐
  │  Next turn           │──▶ Loops until no more tool calls
  │  (model sees results)│    or MAX_TURNS (20) reached
  └──────────────────────┘
```

1. **You type a prompt** → sent to Ollama with tool schemas
2. **Model streams text + returns `tool_calls`** via native API
3. **Tools execute locally** → results displayed in Rich panels
4. **Results sent back** as `role: "tool"` messages
5. **Model continues** → decides next action or finishes
6. **Loop until done** → model responds with no tool calls = task complete

---

## 🔒 Sandbox & Guardrails

The agent operates in a **sandboxed `projects/` directory** that is automatically created inside your current working directory. This prevents the agent from accidentally modifying its own source code or cluttering your filesystem.

### Protections:

| Guard | Description |
|-------|-------------|
| **Directory boundary** | All file operations (read, write, list) are confined to the `projects/` directory |
| **Path traversal block** | `../../` and absolute paths that escape the sandbox are rejected |
| **Source protection** | The `codeagent/` package directory cannot be read or modified |
| **Extension block** | Dangerous file types (`.exe`, `.bat`, `.ps1`, `.dll`, etc.) cannot be created |
| **Config protection** | Protected files (`pyproject.toml`, `.env`, `.gitignore`) cannot be overwritten |
| **Size limit** | Single file writes are capped at 10 MB |
| **Execution timeout** | Code execution times out after 30 seconds |

---

## 🔧 Configuration

Edit `codeagent/config.py`:

```python
DEFAULT_MODEL = "qwen3.5:9b"   # Change default model
MAX_CONTEXT   = 32768           # Context window (tokens)
MAX_PREDICT   = 8192            # Max output tokens per turn
TEMPERATURE   = 0.2             # 0.0 = deterministic, 1.0 = creative
MAX_TURNS     = 20              # Max agentic loop iterations
```

### Adding a new tool

1. Add the function in `codeagent/tools.py`
2. Register in `TOOL_REGISTRY` and `TOOL_DESCRIPTIONS`
3. Add the schema in `OLLAMA_TOOLS` in `codeagent/cli.py`

---

## 🤔 Recommended Models

| Model | Size | RAM | Best For |
|-------|------|-----|----------|
| `qwen3.5:9b` | 9B | ~8 GB | Great reasoning + tool calling |
| `qwen2.5-coder:7b` | 7B | ~6 GB | Fast, excellent code quality |
| `qwen2.5-coder:32b` | 32B | ~24 GB | Near-GPT4 code quality |
| `gemma4:latest` | — | ~8 GB | Google's latest |
| `llama3.1:8b` | 8B | ~8 GB | General purpose + code |

---

## 🐛 Troubleshooting

| Issue | Fix |
|-------|-----|
| `coder` not found | Add `.venv\Scripts` to PATH or use `.venv\Scripts\coder.exe` |
| Cannot connect to Ollama | Run `ollama serve` (if error = already running) |
| Model not found | `ollama pull MODEL_NAME` |
| Slow responses | Reduce `MAX_CONTEXT` or use a smaller model |
| Model not calling tools | Use `qwen3.5:9b` — it supports native tool calling well |

---

## 📄 License

MIT — do whatever you want with it.
