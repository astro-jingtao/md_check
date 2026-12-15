# Deploying the Skill Shipped in This Package

The md-check Python package ships a Claude Agent Skill inside itself, under its `skills/` directory. This guide is written for the agent (or person) deploying it on a machine that carries no dedicated skill-deployment tooling — everything needed is in this file.

Paths here resolve through the **installed package**, never through a source checkout. Find them with:

```console
python -m md_check.skills
```

which prints the skills root (inside the installed `md_check` package), the deployable skill directory, and this guide's location. In code, `md_check.skills.skill_dir()` returns the deployable directory.

## What a skill entry looks like

The package's skills tree has two layers per skill:

```text
<skills root>/
├── SKILL-DEPLOY.md        this guide
└── md-check/              container (a packaging concept)
    ├── skill/             the skill proper — SKILL.md plus supporting files
    └── meta.yaml          external-dependency metadata — read, never deployed
```

Only `md-check/skill/` is deployed. `meta.yaml` stays behind: it declares what the skill expects from its environment, and you read it before linking (section below).

## Deployment is a directory link

Make the skill visible to Claude Code by linking its `skill/` directory into a skills directory:

| target | link path | points at |
| ------ | --------- | --------- |
| user level (every project) | `~/.claude/skills/md-check` | `<skills root>/md-check/skill` |
| project level (one project) | `<project>/.claude/skills/md-check` | same target |

Prefer a link over a copy — a link into the installed package reflects the package version you upgrade with; a copy drifts the moment either side changes. When a link is impossible (privilege, filesystem), copy the directory instead and note that package upgrades will not reach the copy.

Commands — replace `<skills root>` with the path `python -m md_check.skills` printed (typically `<site-packages>/md_check/skills`). The skills directory is created first when the machine does not have it yet; a link needs its parent directory.

Linux / macOS:

```bash
mkdir -p ~/.claude/skills
ln -s <skills root>/md-check/skill ~/.claude/skills/md-check
```

Windows (PowerShell):

```powershell
New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
New-Item -ItemType SymbolicLink -Path "$HOME\.claude\skills\md-check" -Target "<skills root>\md-check\skill"
```

Windows requires Developer Mode or the "Create symbolic links" account right to create a symlink; a failure mentioning privilege or WinError 1314 means neither is present — enable one, or fall back to a copy:

```powershell
Copy-Item -Recurse <skills root>\md-check\skill "$HOME\.claude\skills\md-check"
```

Create a directory symlink, never a Windows junction: recursive removers (`git worktree remove`, `git clean`) walk through a junction into its target and can delete the package's content, while a symlink is removed as the link itself.

## Before linking: read meta.yaml

`md-check/meta.yaml` declares the skill's expectations of its environment:

| field | meaning | what you do before deploying |
| ----- | ------- | ---------------------------- |
| `depends-on` | other skills this one hard-requires to function | deploy them together — the same link procedure for each |
| `requires` | environment requirements | per entry: `home: default` (or no `home`) → verify on this machine now (run the entry's `check:` command when present; otherwise by its `kind` — a python version spec, an importable package name, a command on PATH, an OS); `check: manual` → verify by hand following the entry's `note`; `home: project-env` → nothing to do here — the skill verifies it inside the target project at use time; a `platform:` naming another OS → the entry does not exist here |
| `claude-md` | content the environment's CLAUDE.md should carry | land it in the CLAUDE.md at its `scope` — global → the user's `~/.claude/CLAUDE.md`, project → the target project's `CLAUDE.md`. Check for equivalent existing content first; insert only what is missing, wrapped in the marker pair below. The inserted text states WHAT the discipline is and names the skill — the full HOW lives in the skill body, never in CLAUDE.md |
| `integrates-with`, `notes` | informational linkage and operator notes | read; no action |

For this skill, `requires` names the `md-check` CLI itself — it arrived with the package, so a miss only means the package's scripts directory is not on PATH (run the CLI through the same environment's interpreter instead).

claude-md marker pair — wrap inserted content so future readers can recognize machine-landed blocks:

```markdown
<!-- agent-skill:md-check/<id> -->
…content…
<!-- /agent-skill:md-check/<id> -->
```

An unsatisfied `depends-on` or `requires` entry is a report to the user — the user fixes the gap or consciously continues; never a silent skip. An `install:` command on a missing requirement runs only after the user confirms.

## Safety rules

- Show the plan first — which skills, which links, which findings — before creating anything.
- A real directory or file already sitting at a link destination is a conflict: report it, never delete it. The most you may do, with the user's knowledge, is rename it aside (`md-check.bak.<timestamp>`).
- The procedure is idempotent — re-running it leaves an existing correct link alone.

## After linking

- Verify the deployment: `~/.claude/skills/md-check/SKILL.md` (or the project path) is reachable through the link, and the frontmatter `name:` equals `md-check`.
- To remove a deployment, remove the link itself — on Windows, confirm first that it is a symlink rather than a junction: `Get-Item <path> | Select-Object LinkType` should show `SymbolicLink`.
