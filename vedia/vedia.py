#!/usr/bin/env python3
"""vedia: develop through a tree of tasks, each of which tests a hypothesis.

This file holds the commands that write the task records, the checks on the records, and the hooks
Claude Code runs. How to work with them is in vedia/WORKFLOW.md.
"""
import argparse
import fcntl
import json
import re
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

# Each project clones vedia. The project's own knowledge (task records, world model, its settings) lives
# in knowledges/, an independent repository that vedia ignores, so a clone holds nothing of the project.
VEDIA_DIR = Path(__file__).resolve().parent
ROOT = VEDIA_DIR.parent
KNOWLEDGES = ROOT / "knowledges"
TASKS = KNOWLEDGES / "tasks"
LESSONS = ROOT / "tasks/lessons.md"
STATE_DIR = ROOT / ".vedia"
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

FIELD = re.compile(r"^- ([^:\n]+?):[ \t]*(.*)$", re.M)
EVENT = re.compile(r"^## (start|wait|share|end) (T-\d{4}(?:\.\d+)*)(?:: (.*))?$", re.M)
# A claim of the shared knowledge is written "shared:W-003"
CLAIM_REF = re.compile(r"(?:shared:)?W-\d{3}\b")
# A commit to knowledges/ names the top-level task it records
TRAILER = re.compile(r"^Task: (T-\d{4}|none \(.+\))$", re.M)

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
    CONFIG: json.dumps({"name": ROOT.name, "product_dirs": [], "recommendations": []}, indent=2) + "\n",
}


def git(*args, repo=ROOT, stdin=None):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, input=stdin)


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
    TASKS.mkdir(parents=True, exist_ok=True)
    for path, content in TEMPLATES.items():
        if not path.exists():
            path.write_text(content)
    # The hooks of the inner repositories are only pointed to from their .git/config; nothing is put in their trees
    hooks = [(KNOWLEDGES, str(KNOWLEDGE_HOOKS))]
    return max(git("config", "core.hooksPath", path, repo=repo).returncode for repo, path in hooks)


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
    commit_msg = commands.add_parser("commit-msg")
    commit_msg.add_argument("path")
    commit_msg.set_defaults(handler=cmd_commit_msg)
    for name, handler in [("status", cmd_status), ("check", cmd_check), ("init", cmd_init)]:
        commands.add_parser(name).set_defaults(handler=handler)
    args = parser.parse_args()
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
