#!/usr/bin/env python3
"""vedia: develop through a tree of tasks, each of which tests a hypothesis.

This file holds the commands that write the task records, the checks on the records, and the hooks
Claude Code runs. How to work with them is in vedia/WORKFLOW.md.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

# Each project clones vedia. The project's own knowledge (task records, world model, its settings) lives
# in knowledges/, an independent repository that vedia ignores, so a clone holds nothing of the project.
VEDIA_DIR = Path(__file__).resolve().parent
ROOT = VEDIA_DIR.parent
KNOWLEDGES = ROOT / "knowledges"
TASKS = KNOWLEDGES / "tasks"
REPRODUCTIONS = KNOWLEDGES / "reproductions"
LESSONS = ROOT / "tasks/lessons.md"
STATE_DIR = ROOT / ".vedia"
JOURNAL = STATE_DIR / "journal"
STATE = STATE_DIR / "state.json"
STATE_LOCK = STATE_DIR / "state.lock"
# vedia's own settings live in vedia.json, the project's in knowledges/vedia.json
BASE_CONFIG = ROOT / "vedia.json"
CONFIG = KNOWLEDGES / "vedia.json"
BASE_KEYS = {"max_actions_per_task", "commit_trailers"}
KNOWLEDGE_HOOKS = VEDIA_DIR / "githooks"
CLI = "python3 vedia/vedia.py"

COMPARISONS = {"match", "mismatch", "inconclusive"}
START_FIELDS = ["time", "premise", "hypothesis", "prediction"]
END_FIELDS = ["time", "result", "comparison", "evidence", "update"]
HYPOTHESIS_FIELDS = ["hypothesis", "fails if"]

FIELD = re.compile(r"^- ([^:\n]+?):[ \t]*(.*)$", re.M)
EVENT = re.compile(r"^## (start|wait|share|end) (T-\d{4}(?:\.\d+)*)(?:: (.*))?$", re.M)
# A claim of the shared knowledge is written "shared:W-003"
CLAIM_REF = re.compile(r"(?:shared:)?W-\d{3}\b")
# A commit to knowledges/ names the top-level task it records
TRAILER = re.compile(r"^Task: (T-\d{4}|none \(.+\))$", re.M)
GIT_BYPASS = re.compile(r"\bgit\b[^\n;&|]*(?:--no-verify|core\.hooksPath|\bcommit\b[^\n;&|]*\s-n\b)")

# The commands that write or read the records run outside tasks too
FREE_COMMANDS = {"start", "end", "wait", "status", "check", "init"}
VEDIA_CALL = re.compile(r"(?<![\w-])vedia\.py\b")
WRITE_TOOLS = {"Edit", "Write", "NotebookEdit"}
READ_TOOLS = {"Read", "Grep", "Glob"}
FREE_READ = [KNOWLEDGES, VEDIA_DIR, ROOT / "CLAUDE.md", ROOT / "tasks", BASE_CONFIG]
RUNNING_TASK_TYPES = {"subagent", "workflow"}
# How a background subagent's completion notice starts. Its prompt_id changes when it starts a new turn, so it cannot tell them apart
TASK_NOTIFICATION = "<task-notification>"

START_USAGE = (
    f'{CLI} start --request "summary of the user\'s request (top-level tasks only)" --title "title" '
    '--premise "IDs of the world-model claims it relies on (e.g. W-001, W-003), or none" '
    '--hypothesis "hypothesis" --prediction "what will be observed if the hypothesis holds"'
)
END_USAGE = (
    f'{CLI} end --result "what was observed" --comparison "match|mismatch|inconclusive" '
    '--update "IDs of the updated claims (e.g. W-003), or none (reason)" --evidence "evidence (e.g. rep:R-0001), or none"'
)
WAIT_USAGE = f'{CLI} wait --for "what the user should check"'
TEMPLATES = {
    CONFIG: json.dumps({
        "name": ROOT.name,
        "product_dirs": [],
        "versions": {},
        "trial": {"env": {}, "guard_paths": []},
        "recommendations": [],
    }, indent=2) + "\n",
}


class Store:
    """Where world-model claims and reproductions live."""

    def __init__(self, prefix, base, world_model, reproductions, config):
        self.prefix = prefix  # put before IDs to tell them from another store's
        self.base = base  # the root of the store's paths, and the git repository that tracks it
        self.world_model = world_model
        self.reproductions = reproductions
        self.config = config


PROJECT_STORE = Store("", KNOWLEDGES, KNOWLEDGES / "world-model", REPRODUCTIONS, lambda: load_config())


def git(*args, repo=ROOT, stdin=None):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, input=stdin)


def sh(command):
    return subprocess.run(command, shell=True, capture_output=True, text=True, check=True).stdout.strip()


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def single_line(text):
    return " ".join(text.split())


def fail(message):
    print(message, file=sys.stderr)
    return 1


def load_config():
    """Read vedia's settings (vedia.json) together with the project's (knowledges/vedia.json)."""
    return {**json.loads(BASE_CONFIG.read_text()), **json.loads(CONFIG.read_text())}


def recommendations():
    items = load_config()["recommendations"]
    return "Recommended (nothing stops you, but think about each every time):\n" + "\n".join(f"- {item}" for item in items) if items else ""


def current_versions(config):
    return {name: sh(command) for name, command in config["versions"].items()}


def load_state():
    return json.loads(STATE.read_text()) if STATE.exists() else {"counts": {}, "last_prompt": None}


@contextmanager
def locked_state():
    """Serialize hooks that run in parallel (subagents, parallel tool calls) so none overwrites another's update."""
    STATE_DIR.mkdir(exist_ok=True)
    with open(STATE_LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = load_state()
        yield state
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2))


# ---- task records ----

def task_files():
    return sorted(TASKS.glob("T-[0-9][0-9][0-9][0-9].md"))


def read_events():
    events, errors = [], []
    for path in task_files():
        text = path.read_text()
        relative = path.relative_to(ROOT)
        errors += [f"{relative}: the heading \"{line}\" is malformed"
                   for line in text.splitlines() if line.startswith("## ") and not EVENT.match(line)]
        matches = list(EVENT.finditer(text))
        for i, match in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            if not match.group(2).startswith(path.stem):
                errors.append(f"{relative}: {match.group(2)} belongs to another top-level task")
            events.append({"kind": match.group(1), "id": match.group(2), "title": match.group(3),
                           "fields": dict(FIELD.findall(text[match.end():end])), "file": path})
    return events, errors


def replay(events):
    """Replay the records in order. Returns each task's state and the open tasks from the outermost in."""
    info, stack, errors = {}, [], []
    for event in events:
        task_id, kind, fields = event["id"], event["kind"], event["fields"]
        if kind == "start":
            parent = task_id.rsplit(".", 1)[0] if "." in task_id else None
            if task_id in info:
                errors.append(f"{task_id}: started twice")
                continue
            if parent != (stack[-1] if stack else None):
                errors.append(f"{task_id}: not a subtask of the innermost open task ({stack[-1] if stack else 'none'}) when it started")
            required = START_FIELDS + (["request"] if parent is None else [])
            errors += [f"{task_id}: the start's \"{name}\" is empty" for name in required if not fields.get(name)]
            info[task_id] = {"title": event["title"], "start": fields, "end": None, "waits": [], "shares": [], "children": 0}
            if parent in info:
                info[parent]["children"] += 1
            stack.append(task_id)
            continue
        if not stack or stack[-1] != task_id:
            errors.append(f"{task_id}: not the innermost open task at its {kind}")
            continue
        if kind == "wait":
            info[task_id]["waits"].append(fields)
        elif kind == "share":
            info[task_id]["shares"].append(fields)
        else:
            errors += [f"{task_id}: the end's \"{name}\" is empty" for name in END_FIELDS if not fields.get(name)]
            if fields.get("comparison") and fields["comparison"] not in COMPARISONS:
                errors.append(f"{task_id}: the comparison \"{fields['comparison']}\" is not one of {', '.join(sorted(COMPARISONS))}")
            info[task_id]["end"] = fields
            stack.pop()
    return info, stack, errors


def tasks():
    events, errors = read_events()
    info, stack, replay_errors = replay(events)
    return events, info, stack, errors + replay_errors


def append_event(task_id, kind, title, fields):
    path = TASKS / f"{task_id.split('.')[0]}.md"
    heading = f"## {kind} {task_id}" + (f": {title}" if title else "")
    body = "".join(f"- {name}: {single_line(value)}\n" for name, value in fields.items())
    prefix = "\n" if path.exists() else ""
    with open(path, "a") as record:
        record.write(f"{prefix}{heading}\n{body}")


# ---- reproductions ----

def reproduction_dirs(store=PROJECT_STORE):
    return {path.name[:6]: path for path in sorted(store.reproductions.glob("R-[0-9][0-9][0-9][0-9]-*")) if path.is_dir()}


def input_hashes(directory):
    return {
        path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.name != "evidence.json"
    }


def expected_lines(directory):
    path = directory / "expected.txt"
    return [line for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def guard_state(paths):
    state = {}
    for path in paths:
        if path.exists():
            entries = [path, *sorted(path.iterdir())] if path.is_dir() else [path]
            state[str(path)] = [(entry.name, entry.stat().st_mtime_ns) for entry in entries]
    return state


def run_once(directory, trial):
    work = Path(tempfile.mkdtemp(prefix="vedia-trial-"))
    try:
        env = {**os.environ, **{name: value.replace("{work}", str(work)) for name, value in trial["env"].items()}}
        return subprocess.run(["bash", str(directory / "run.sh"), str(work / "run")],
                              capture_output=True, text=True, env=env, timeout=600)
    finally:
        shutil.rmtree(work)


def cmd_new_rep(args):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.name):
        return fail("Name it with lowercase letters, digits and hyphens")
    store = PROJECT_STORE
    number = max((int(reproduction_id[2:]) for reproduction_id in reproduction_dirs(store)), default=0) + 1
    directory = store.reproductions / f"R-{number:04d}-{args.name}"
    directory.mkdir(parents=True)
    (directory / "hypothesis.md").write_text("".join(f"- {field}: \n" for field in HYPOTHESIS_FIELDS))
    (directory / "expected.txt").write_text("")
    (directory / "run.sh").write_text("#!/usr/bin/env bash\n# usage: run.sh <working directory>\nset -euo pipefail\nwork=$1\nmkdir -p \"$work\"\n")
    print(f"{directory.relative_to(ROOT)} created. Write hypothesis.md, expected.txt and run.sh, then run "
          f"{CLI} trial {store.prefix}R-{number:04d}")
    return 0


def cmd_trial(args):
    store = PROJECT_STORE
    directory = reproduction_dirs(store).get(args.reproduction.removeprefix(store.prefix))
    if directory is None:
        return fail(f"There is no reproduction {args.reproduction}")
    hypothesis = dict(FIELD.findall((directory / "hypothesis.md").read_text())) if (directory / "hypothesis.md").exists() else {}
    problems = [f"\"{name}\" in hypothesis.md is empty" for name in HYPOTHESIS_FIELDS if not hypothesis.get(name)]
    if not expected_lines(directory):
        problems.append("expected.txt holds no prediction")
    if problems:
        return fail("Write the hypothesis and the prediction first:\n" + "\n".join(problems))

    config = store.config()
    guards = [Path(path).expanduser() for path in config["trial"]["guard_paths"]]
    before = guard_state(guards)
    runs = [run_once(directory, config["trial"]) for _ in range(2)]
    reproducible = all(run.returncode == 0 for run in runs) and runs[0].stdout == runs[1].stdout
    unmatched = [line for line in expected_lines(directory) if line not in runs[0].stdout]
    record = {
        "reproduction": args.reproduction,
        "recorded_at": now(),
        "versions": current_versions(config),
        "inputs": input_hashes(directory),
        "return_codes": [run.returncode for run in runs],
        "reproducible": reproducible,
        "expectation_matched": not unmatched,
        "unmatched_expectations": unmatched,
        "guard_unchanged": before == guard_state(guards),
        "stdout": runs[0].stdout if reproducible else [run.stdout for run in runs],
    }
    (directory / "evidence.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    print(runs[0].stdout, end="")
    print(f"reproduced: {reproducible} / matched the prediction: {not unmatched} / guarded paths unchanged: {record['guard_unchanged']}")
    for run in runs:
        if run.returncode:
            print(run.stderr[-2000:], file=sys.stderr)
    return 0 if reproducible else 1


# ---- checks ----

def independent(repo):
    toplevel = git("rev-parse", "--show-toplevel", repo=repo)
    return toplevel.returncode == 0 and Path(toplevel.stdout.strip()).resolve() == repo.resolve()


def nested_repo_problems(repo, label, hooks_path):
    """A repository inside the clone (knowledges/, a product) must be independent, ignored by vedia, and have its hooks on."""
    if not independent(repo):
        return [f"{label} is not an independent git repository"]
    relative = repo.relative_to(ROOT).as_posix()
    problems = [] if git("check-ignore", "-q", relative).returncode == 0 else [f"vedia's git does not ignore {relative}. Check vedia's .gitignore"]
    if git("config", "core.hooksPath", repo=repo).stdout.strip() != hooks_path:
        problems.append(f"the git hooks of {label} are off. Run {CLI} init")
    return problems


def config_problems():
    project = json.loads(CONFIG.read_text())
    problems = [f"knowledges/vedia.json holds vedia's setting {key}. Put it in vedia.json" for key in sorted(BASE_KEYS & project.keys())]
    if not project.get("name"):
        problems.append("knowledges/vedia.json has no name (the project's name)")
    return problems


def check():
    """Return what in the records breaks the rules."""
    _, _, _, errors = tasks()
    errors += nested_repo_problems(KNOWLEDGES, "knowledges/", str(KNOWLEDGE_HOOKS))
    errors += config_problems()
    if git("rev-parse", "--verify", "-q", "HEAD", repo=KNOWLEDGES).returncode == 0:
        diff = git("diff", "HEAD", "--unified=0", "--", "tasks", repo=KNOWLEDGES).stdout.splitlines()
        if any(line.startswith("-") and not line.startswith("---") for line in diff):
            errors.append("knowledges/tasks: an existing line was changed. Task records are only appended to")
    return errors


# ---- task commands ----

def cmd_start(args):
    _, info, stack, errors = tasks()
    if errors:
        return fail("The task records break the rules, so no task can start:\n" + "\n".join(errors))
    if stack and args.request:
        return fail(f"Task {stack[-1]} is open. For a new request, end every open task first ({END_USAGE}). "
                    "For part of the current request, start a subtask without --request")
    if not stack and not args.request:
        return fail("No task is open, so this is a top-level task. Give --request, a summary of the user's request")
    premise = single_line(args.premise)
    if not CLAIM_REF.findall(premise) and not premise.startswith("none"):
        return fail("--premise takes the IDs of world-model claims (e.g. W-001, W-003), or none")
    if stack:
        task_id = f"{stack[-1]}.{info[stack[-1]]['children'] + 1}"
    else:
        task_id = f"T-{max((int(path.stem[2:]) for path in task_files()), default=0) + 1:04d}"
    fields = {"time": now()}
    if args.request:
        fields["request"] = args.request
    fields.update({"premise": premise, "hypothesis": args.hypothesis, "prediction": args.prediction})
    append_event(task_id, "start", single_line(args.title), fields)
    blocks = [block for block in (recommendations(),) if block]
    print(f"Started {task_id}. When the work is done, compare the result with the prediction, update what is understood, and end it:\n"
          f"{END_USAGE}" + "".join(f"\n{block}" for block in blocks))
    return 0


def cmd_wait(args):
    _, _, stack, errors = tasks()
    if errors or not stack:
        return fail("\n".join(errors) or "No task is open")
    append_event(stack[-1], "wait", None, {"time": now(), "waiting for": args.waiting_for})
    print(f"Recorded that {stack[-1]} waits for the user. Tell the user what to check, and end the turn")
    return 0


def cmd_end(args):
    _, info, stack, errors = tasks()
    if errors or not stack:
        return fail("\n".join(errors) or "No task is open")
    task_id = stack[-1]
    if args.comparison not in COMPARISONS:
        return fail(f"--comparison is one of {', '.join(sorted(COMPARISONS))}")
    update = single_line(args.update)
    updated = CLAIM_REF.findall(update)
    if not updated and not update.startswith("none"):
        return fail("--update takes the IDs of the claims you updated, or none (reason)")
    if update.startswith("none") and not re.match(r"none \(.+\)", update):
        return fail("Without an update, give the reason: none (reason)")
    if args.comparison == "mismatch" and not updated:
        if not update.startswith("none (mistake"):
            return fail("The result does not match the prediction, but nothing was updated. Update the world model, or start a subtask that "
                        "finds the cause. If the cause was a mistake in the work, write none (mistake: what it was) and a lesson in tasks/lessons.md")
        started = datetime.fromisoformat(info[task_id]["start"]["time"])
        if not LESSONS.exists() or datetime.fromtimestamp(LESSONS.stat().st_mtime).astimezone() < started:
            return fail("To call it a mistake in the work, write a lesson in tasks/lessons.md after this task started")
    problems = check()
    if problems:
        return fail("The records break the rules, so the task cannot end:\n" + "\n".join(problems))

    fields = {"time": now(), "result": args.result, "comparison": args.comparison,
              "evidence": single_line(args.evidence), "update": update}
    append_event(task_id, "end", None, fields)
    with locked_state() as state:
        state["counts"].pop(task_id, None)
    if "." in task_id:
        print(f"Ended {task_id}; back in {task_id.rsplit('.', 1)[0]}. Draw the next hypothesis from what was just understood, "
              "and start it as a subtask, or end the parent")
        return 0
    title, request = info[task_id]["title"], info[task_id]["start"]["request"]
    git("add", "-A", repo=KNOWLEDGES)
    result = git("commit", "-q", "-F", "-", stdin=commit_message(title, request, args.result, task_id), repo=KNOWLEDGES)
    if result.returncode:
        return fail(f"Ended {task_id}, but committing knowledges/ failed. Fix the cause and commit:\n{result.stderr}")
    print(f"Ended and committed {task_id}. Report the result and what is now understood to the user")
    return 0


def commit_message(title, request, result, task_ref):
    trailers = load_config()["commit_trailers"]
    lines = [title, "", f"Request: {request}", f"Result: {result}", "", f"Task: {task_ref}"]
    return "\n".join(lines + (["", *trailers] if trailers else [])) + "\n"


def cmd_status(_args=None):
    _, info, stack, errors = tasks()
    for task_id in stack:
        print(f"Open: {task_id} {info[task_id]['title']} / hypothesis: {info[task_id]['start']['hypothesis']}")
    if not stack:
        print("No task is open")
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors else 0


def cmd_check(_args=None):
    errors = check()
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors else 0


def cmd_commit_msg(args):
    if not TRAILER.search(Path(args.path).read_text()):
        return fail("The commit message needs \"Task: T-XXXX\" or \"Task: none (reason)\"")
    return 0


def cmd_init(_args=None):
    """Set up knowledges/ and turn the git hooks on. Run after cloning, and after changing product_dirs."""
    if not independent(KNOWLEDGES):
        KNOWLEDGES.mkdir(exist_ok=True)
        git("init", "-q", repo=KNOWLEDGES)
    for directory in (TASKS, REPRODUCTIONS):
        directory.mkdir(parents=True, exist_ok=True)
    for path, content in TEMPLATES.items():
        if not path.exists():
            path.write_text(content)
    # The hooks of the inner repositories are only pointed to from their .git/config; nothing is put in their trees
    hooks = [(KNOWLEDGES, str(KNOWLEDGE_HOOKS))]
    return max(git("config", "core.hooksPath", path, repo=repo).returncode for repo, path in hooks)


# ---- Claude Code hooks ----

def resolve(path):
    candidate = Path(path).expanduser()
    return (candidate if candidate.is_absolute() else ROOT / candidate).resolve()


def within(path, bases):
    return any(path == base.resolve() or base.resolve() in path.parents for base in bases)


def vedia_command(command):
    """When the command is a single vedia command, return its subcommand."""
    if "$(" in command or "`" in command:
        return None
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    if any(token and set(token) <= set("();<>|&") for token in tokens):
        return None
    if len(tokens) >= 3 and tokens[0] == "python3" and resolve(tokens[1].replace("$CLAUDE_PROJECT_DIR", str(ROOT))) == VEDIA_DIR / "vedia.py":
        return tokens[2]
    return None


def deny(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}, ensure_ascii=False))
    return 0


def cmd_pre_tool(_args=None):
    payload = json.load(sys.stdin)
    tool, tool_input = payload["tool_name"], payload["tool_input"]
    command = tool_input.get("command", "") if tool == "Bash" else ""
    targets = [resolve(tool_input[key]) for key in ("file_path", "notebook_path", "path") if tool_input.get(key)]
    if GIT_BYPASS.search(command):
        return deny("Getting around git hooks is not allowed. Fix what the hook reports")
    if vedia_command(command) in FREE_COMMANDS:
        return 0
    if tool in WRITE_TOOLS and any(within(target, [TASKS]) for target in targets):
        return deny(f"Task records are not edited directly. Write them with {CLI} start / wait / end")
    if tool in WRITE_TOOLS and any(target.name == "evidence.json" for target in targets):
        return deny(f"evidence.json is not edited directly. {CLI} trial records it")
    if tool in READ_TOOLS and targets and all(within(target, FREE_READ) for target in targets):
        return 0
    _, _, stack, errors = tasks()
    if errors:
        return deny("The task records break the rules. Fix them before working:\n" + "\n".join(errors))
    if not stack:
        return deny("No task is open, so this was refused. All work happens inside a task. Start one first:\n"
                    f"{START_USAGE}\nThe world model in knowledges/ can be read before starting, to choose the premise. How to work is in vedia/WORKFLOW.md")
    limit = load_config()["max_actions_per_task"]
    current = stack[-1]
    with locked_state() as state:
        count = state["counts"].get(current, 0) + 1
        if count <= limit:
            state["counts"][current] = count
    if count > limit:
        return deny(f"Task {current} has reached {limit} actions. Compare the result with the prediction, update the understanding, and end it:\n"
                    f"{END_USAGE}\nor start the next hypothesis as a subtask:\n{START_USAGE}")
    return 0


def cmd_prompt(_args=None):
    payload = json.load(sys.stdin)
    # This hook also fires on a background subagent's completion notice. Keep only the user's turns, so a wait is not undone
    if not payload.get("prompt", "").startswith(TASK_NOTIFICATION):
        with locked_state() as state:
            state["last_prompt"] = now()
    _, info, stack, errors = tasks()
    if errors:
        print("The task records break the rules:\n" + "\n".join(errors))
    elif stack:
        path = " > ".join(f"{task_id} {info[task_id]['title']}" for task_id in stack)
        print(f"Open: {path}\nIf this message is part of that work, go on inside it. If it is a new request, end the open tasks first ({END_USAGE})")
    else:
        print(f"No task is open. If this message needs work (reading files, running commands, editing), start a top-level task first:\n{START_USAGE}\n"
              "No task is needed to answer a question or a remark")
    return 0


def session_lines():
    """What every session starts with, also after a compaction."""
    errors = check()
    _, info, stack, _ = tasks()
    lines = ["# Developing through tasks (vedia/WORKFLOW.md)", ""]
    if errors:
        lines += ["## The records break the rules (fix them first)", *[f"- {error}" for error in errors], ""]
    lines += [
        "## Commands",
        f"- start a task: {START_USAGE}",
        f"- end a task: {END_USAGE}",
        f"- wait for the user: {WAIT_USAGE}",
        f"- see the open tasks: {CLI} status",
        "",
        "## Open tasks",
        *([f"- {task_id} {info[task_id]['title']}" for task_id in stack] or ["- none"]),
    ]
    return lines


def cmd_session_start(_args=None):
    json.load(sys.stdin)
    print("\n".join(session_lines()))
    return 0


def truncate(value, limit=4000):
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + f"...({len(value) - limit} characters left out)"
    if isinstance(value, dict):
        return {key: truncate(item, limit) for key, item in value.items()}
    if isinstance(value, list):
        return [truncate(item, limit) for item in value]
    return value


def cmd_journal(_args=None):
    payload = json.load(sys.stdin)
    _, _, stack, _ = tasks()
    JOURNAL.mkdir(parents=True, exist_ok=True)
    record = {
        "time": now(),
        "task": stack[-1] if stack else None,
        "agent_id": payload.get("agent_id"),
        "agent_type": payload.get("agent_type"),
        "event": payload["hook_event_name"],
        "tool": payload["tool_name"],
        "input": truncate(payload["tool_input"]),
        "result": truncate(payload.get("tool_response", payload.get("error"))),
    }
    with open(JOURNAL / f"{datetime.now():%Y-%m-%d}.jsonl", "a") as journal:
        journal.write(json.dumps(record, ensure_ascii=False) + "\n")
    return 0


def waiting_for_user(info, stack, state):
    """What the innermost task waits for, when it recorded a wait after the user's last message."""
    if not stack or not info[stack[-1]]["waits"]:
        return None
    wait = info[stack[-1]]["waits"][-1]
    last_prompt = state["last_prompt"]
    if last_prompt and datetime.fromisoformat(wait["time"]) <= datetime.fromisoformat(last_prompt):
        return None
    return wait.get("waiting for")


def uncommitted_top_levels(info):
    return [
        task_id for task_id, item in info.items()
        if "." not in task_id and item["end"]
        and (git("ls-files", "--error-unmatch", f"tasks/{task_id}.md", repo=KNOWLEDGES).returncode
             or git("diff", "--quiet", "HEAD", "--", f"tasks/{task_id}.md", repo=KNOWLEDGES).returncode)
    ]


def cmd_stop(_args=None):
    payload = json.load(sys.stdin)
    problems = check()
    _, info, stack, _ = tasks()
    # A running subagent resumes the turn with its completion notice, so the turn may end
    running = [task for task in payload.get("background_tasks", [])
               if task.get("type") in RUNNING_TASK_TYPES and task.get("status") == "running"]
    if stack and not running and waiting_for_user(info, stack, load_state()) is None:
        problems.append(f"Task {stack[-1]} is still open. Compare the result with the prediction and end it ({END_USAGE}). "
                        f"To wait for the user, record what it waits for ({WAIT_USAGE})")
    problems += [f"The record of top-level task {task_id} is not committed. Commit it" for task_id in uncommitted_top_levels(info)]
    if not problems:
        return 0
    message = "The rules are broken:\n" + "\n".join(f"- {problem}" for problem in problems)
    # The second time, stop anyway so the turn does not loop forever, but show the user what is broken
    if payload.get("stop_hook_active"):
        print(json.dumps({"systemMessage": message}, ensure_ascii=False))
    else:
        print(json.dumps({"decision": "block", "reason": message}, ensure_ascii=False))
    return 0


def main():
    parser = argparse.ArgumentParser(prog=CLI)
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="start a task")
    start.add_argument("--request", help="summary of the user's request (top-level tasks only)")
    start.add_argument("--title", required=True)
    start.add_argument("--premise", required=True, help="IDs of the claims it relies on, or none")
    start.add_argument("--hypothesis", required=True)
    start.add_argument("--prediction", required=True, help="what will be observed if the hypothesis holds")
    start.set_defaults(handler=cmd_start)
    end = commands.add_parser("end", help="end the innermost open task")
    end.add_argument("--result", required=True)
    end.add_argument("--comparison", required=True, help="match, mismatch, or inconclusive")
    end.add_argument("--update", required=True, help="IDs of the updated claims, or none (reason)")
    end.add_argument("--evidence", required=True, help="evidence (rep:, src:, spec:, task:, ref:), or none")
    end.set_defaults(handler=cmd_end)
    wait = commands.add_parser("wait", help="record that the innermost task waits for the user")
    wait.add_argument("--for", dest="waiting_for", required=True)
    wait.set_defaults(handler=cmd_wait)
    new_rep = commands.add_parser("new-rep", help="create a reproduction")
    new_rep.add_argument("name")
    new_rep.set_defaults(handler=cmd_new_rep)
    trial = commands.add_parser("trial", help="run a reproduction twice and record what it showed")
    trial.add_argument("reproduction")
    trial.set_defaults(handler=cmd_trial)
    commit_msg = commands.add_parser("commit-msg")
    commit_msg.add_argument("path")
    commit_msg.set_defaults(handler=cmd_commit_msg)
    for name, handler in [("status", cmd_status), ("check", cmd_check), ("init", cmd_init),
                          ("session-start", cmd_session_start), ("prompt", cmd_prompt), ("pre-tool", cmd_pre_tool),
                          ("journal", cmd_journal), ("stop", cmd_stop)]:
        commands.add_parser(name).set_defaults(handler=handler)
    args = parser.parse_args()
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
