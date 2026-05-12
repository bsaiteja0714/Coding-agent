"""
project_manager.py — Project Lifecycle & Journal System

Manages the 4-phase build cycle for every project:
  Phase 1: MVP      — minimal skeleton, all components defined
  Phase 2: Improve  — flesh out each component properly
  Phase 3: Patch    — targeted changes from user prompts
  Phase 4: Upgrade  — polish, performance, best practices

Also maintains a living journal (project.journal.md) for every project.
"""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Optional

# ── Phase Definitions ─────────────────────────────────────────────

PHASES = {
    1: "MVP",
    2: "IMPROVE",
    3: "PATCH",
    4: "UPGRADE",
}

PHASE_GOALS = {
    1: "Define ALL components as minimal stubs. Every file that will exist in the final project must be created now, even if empty or with placeholder logic. No component should be skipped.",
    2: "Flesh out every stub created in Phase 1. Implement real logic, real data structures, real error handling. Do not add new components — improve what exists.",
    3: "Apply the user's specific change request surgically. Read the affected files first. Change only what is needed. Do not refactor unrelated code.",
    4: "Upgrade everything: add type hints, docstrings, input validation, logging, tests, README. Make it production-worthy. Fix any known issues from the journal.",
}

PHASE_RULES = {
    1: """
PHASE 1 — MVP RULES (follow strictly):
- Start by writing a <plan> listing EVERY file the project will need.
- Create ALL files now, even if they are stubs (e.g. `def process(): pass`).
- Write a clear module docstring in every file explaining its purpose.
- Create the project structure: main entry point, modules, config, README stub.
- Do NOT implement full logic yet — that is Phase 2.
- End by updating the journal with: what was scaffolded, what each component does.
""",
    2: """
PHASE 2 — IMPROVE RULES (follow strictly):
- Read every file created in Phase 1 before writing anything.
- Implement real logic in each module one at a time.
- After implementing each module, run it to verify it works before moving on.
- Do not create new files — only improve existing ones.
- If you discover a missing component, note it in the journal but do not add it yet.
- End by running the full project and reporting what works and what doesn't.
""",
    3: """
PHASE 3 — PATCH RULES (follow strictly):
- Read the journal first to understand current project state.
- Read ONLY the files relevant to the requested change.
- Make the surgical change — do not refactor anything else.
- Run the affected code to verify the patch works.
- Update the journal: what changed, why, any side effects noticed.
""",
    4: """
PHASE 4 — UPGRADE RULES (follow strictly):
- Read the journal's "issues" and "what to change" sections first.
- Add proper type hints to all functions.
- Add docstrings to all classes and public methods.
- Add input validation and error handling everywhere it's missing.
- Write at least basic tests for core functionality.
- Update README with setup instructions, usage examples, and architecture notes.
- End with a full journal update marking the project as production-ready (or listing blockers).
""",
}


# ── Project State ─────────────────────────────────────────────────

class ProjectState:
    """
    Tracks the lifecycle state of a single project.
    Persisted to .project_state.json in the project directory.
    """

    def __init__(self, project_dir: Path):
        self.project_dir = project_dir
        self.state_file = project_dir / ".project_state.json"
        self._data = self._load()

    def _load(self) -> dict:
        if self.state_file.exists():
            try:
                return json.loads(self.state_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {
            "name": self.project_dir.name,
            "created_at": datetime.now().isoformat(),
            "current_phase": 1,
            "phases_completed": [],
            "components": [],        # list of {name, file, status, description}
            "known_issues": [],
            "last_updated": datetime.now().isoformat(),
        }

    def save(self):
        self.state_file.write_text(
            json.dumps(self._data, indent=2, default=str),
            encoding="utf-8",
        )

    @property
    def current_phase(self) -> int:
        return self._data["current_phase"]

    @property
    def name(self) -> str:
        return self._data["name"]

    @property
    def components(self) -> list:
        return self._data.get("components", [])

    @property
    def known_issues(self) -> list:
        return self._data.get("known_issues", [])

    def advance_phase(self):
        completed = self._data["current_phase"]
        if completed not in self._data["phases_completed"]:
            self._data["phases_completed"].append(completed)
        next_phase = min(completed + 1, 4)
        self._data["current_phase"] = next_phase
        self._data["last_updated"] = datetime.now().isoformat()
        self.save()

    def set_phase(self, phase: int):
        self._data["current_phase"] = max(1, min(4, phase))
        self._data["last_updated"] = datetime.now().isoformat()
        self.save()

    def summary(self) -> str:
        d = self._data
        phases_done = ", ".join(PHASES[p] for p in d["phases_completed"]) or "none"
        current = PHASES[d["current_phase"]]
        issues = len(d.get("known_issues", []))
        components = len(d.get("components", []))
        return (
            f"Project: {d['name']} | "
            f"Phase: {current} | "
            f"Completed: {phases_done} | "
            f"Components: {components} | "
            f"Known issues: {issues}"
        )


# ── Journal ───────────────────────────────────────────────────────

class ProjectJournal:
    """
    A living markdown journal for a project.
    Written to project.journal.md and updated after every phase/patch.
    """

    def __init__(self, project_dir: Path, project_name: str):
        self.path = project_dir / "project.journal.md"
        self.project_name = project_name
        self._ensure_exists()

    def _ensure_exists(self):
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                self._initial_template(),
                encoding="utf-8",
            )

    def _initial_template(self) -> str:
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        return f"""# 📓 Project Journal — {self.project_name}

> Created: {now}
> This journal is maintained automatically by the coding agent.
> It records every decision, implementation, issue, and improvement.

---

## 🎯 Project Overview
_To be filled in after Phase 1 planning._

**Purpose:**
**Tech Stack:**
**Key Components:**

---

## 📋 Phase Log

"""

    def append_entry(
        self,
        phase: int,
        phase_name: str,
        what_happened: str,
        implemented: list[str],
        issues: list[str],
        good: list[str],
        bad: list[str],
        next_steps: list[str],
    ):
        """Append a structured journal entry."""
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        lines = [
            f"### Phase {phase} — {phase_name} | {now}",
            "",
            f"**Summary:** {what_happened}",
            "",
        ]

        if implemented:
            lines.append("**✅ Implemented:**")
            for item in implemented:
                lines.append(f"- {item}")
            lines.append("")

        if issues:
            lines.append("**🐛 Issues Found:**")
            for item in issues:
                lines.append(f"- {item}")
            lines.append("")

        if good:
            lines.append("**👍 What's Working Well:**")
            for item in good:
                lines.append(f"- {item}")
            lines.append("")

        if bad:
            lines.append("**👎 What Needs Work:**")
            for item in bad:
                lines.append(f"- {item}")
            lines.append("")

        if next_steps:
            lines.append("**➡️ Next Steps / To Change:**")
            for item in next_steps:
                lines.append(f"- {item}")
            lines.append("")

        lines.append("---")
        lines.append("")

        with open(self.path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def read(self) -> str:
        return self.path.read_text(encoding="utf-8")

    def get_issues_section(self) -> str:
        """Extract just the issues from all journal entries."""
        content = self.read()
        issues = []
        in_issues = False
        for line in content.splitlines():
            if "**🐛 Issues Found:**" in line:
                in_issues = True
                continue
            if in_issues:
                if line.startswith("**") or line.startswith("###"):
                    in_issues = False
                elif line.startswith("- "):
                    issues.append(line[2:])
        return "\n".join(f"- {i}" for i in issues) if issues else "No issues recorded yet."


# ── Phase System Prompt Builder ───────────────────────────────────

def build_phase_system_prompt(
    base_system_prompt: str,
    project_name: str,
    phase: int,
    journal_content: str,
    state_summary: str,
    user_patch_request: Optional[str] = None,
) -> str:
    """
    Inject phase-specific rules and project context into the system prompt.
    This is the core of the smart agent system.
    """
    phase_name = PHASES[phase]
    phase_goal = PHASE_GOALS[phase]
    phase_rules = PHASE_RULES[phase]

    journal_section = f"""
## 📓 PROJECT JOURNAL (read this before acting)
{journal_content[:3000]}{"...[truncated]" if len(journal_content) > 3000 else ""}
"""

    patch_section = ""
    if phase == 3 and user_patch_request:
        patch_section = f"""
## 🔧 PATCH REQUEST
The user wants this specific change:
"{user_patch_request}"

Apply this change surgically. Read the journal first, then only touch the relevant files.
"""

    injected = f"""
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🚀 ACTIVE PROJECT: {project_name}
📍 CURRENT PHASE: {phase} — {phase_name}
📊 STATE: {state_summary}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

## PHASE GOAL
{phase_goal}

{phase_rules}
{journal_section}
{patch_section}

## JOURNAL UPDATE REQUIREMENT
At the end of your work, you MUST call write_file to append a journal entry to
"project.journal.md" following this exact format:

## JOURNAL_ENTRY
PHASE: {phase} — {phase_name}
SUMMARY: <one sentence>
IMPLEMENTED: <bullet list>
ISSUES: <bullet list or "none">
GOOD: <bullet list>
BAD: <bullet list or "none">
NEXT: <bullet list>
## END_JOURNAL_ENTRY

The write_file call should READ the journal first, append your entry, and write
the whole thing back. This is mandatory — do not skip it.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""

    return base_system_prompt + "\n\n" + injected


# ── Project Manager ───────────────────────────────────────────────

class ProjectManager:
    """
    High-level coordinator for project lifecycle.
    Used by the CLI to manage active projects and phase transitions.
    """

    def __init__(self, workspace: str):
        self.workspace = Path(workspace)
        self._active_project: Optional[str] = None

    @property
    def active_project(self) -> Optional[str]:
        return self._active_project

    def list_projects(self) -> list[dict]:
        projects = []
        for d in sorted(self.workspace.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                state_file = d / ".project_state.json"
                if state_file.exists():
                    try:
                        data = json.loads(state_file.read_text())
                        projects.append({
                            "name": d.name,
                            "phase": data.get("current_phase", 1),
                            "phase_name": PHASES.get(data.get("current_phase", 1), "?"),
                            "completed": data.get("phases_completed", []),
                            "last_updated": data.get("last_updated", "?"),
                        })
                    except Exception:
                        pass
        return projects

    def create_project(self, name: str) -> tuple[ProjectState, ProjectJournal]:
        safe_name = name.lower().replace(" ", "-").replace("/", "-")
        project_dir = self.workspace / safe_name
        project_dir.mkdir(parents=True, exist_ok=True)

        state = ProjectState(project_dir)
        journal = ProjectJournal(project_dir, name)
        state.save()

        self._active_project = safe_name
        return state, journal

    def load_project(self, name: str) -> tuple[Optional[ProjectState], Optional[ProjectJournal]]:
        project_dir = self.workspace / name
        if not project_dir.exists():
            return None, None
        state = ProjectState(project_dir)
        journal = ProjectJournal(project_dir, name)
        self._active_project = name
        return state, journal

    def get_phase_prompt(
        self,
        base_prompt: str,
        project_name: str,
        state: ProjectState,
        journal: ProjectJournal,
        patch_request: Optional[str] = None,
    ) -> str:
        return build_phase_system_prompt(
            base_system_prompt=base_prompt,
            project_name=project_name,
            phase=state.current_phase,
            journal_content=journal.read(),
            state_summary=state.summary(),
            user_patch_request=patch_request,
        )