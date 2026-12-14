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
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

# Each project clones vedia. The project's own knowledge (task records, world model, its settings) lives
# in knowledges/, an independent repository that vedia ignores, so a clone holds nothing of the project.
VEDIA_DIR = Path(__file__).resolve().parent
ROOT = VEDIA_DIR.parent
KNOWLEDGES = ROOT / "knowledges"
TASKS = KNOWLEDGES / "tasks"
# What the project wants the AI told, what every task needs, what discussions decided, and what was decided during
# the open top-level task. CLAUDE.md imports all but the third, so they are in full in every session and after every compaction
INSTRUCTIONS = KNOWLEDGES / "instructions.md"
UNDERSTANDING = KNOWLEDGES / "understanding.md"
DECISIONS = KNOWLEDGES / "decisions.md"
RECENT = KNOWLEDGES / "recent.md"
REPRODUCTIONS = KNOWLEDGES / "reproductions"
STATE_DIR = ROOT / ".vedia"
JOURNAL = STATE_DIR / "journal"
STATE = STATE_DIR / "state.json"
STATE_LOCK = STATE_DIR / "state.lock"
REVIEWS = STATE_DIR / "reviews"
AGENTS = STATE_DIR / "agents"
# vedia's own settings live in vedia.json, the project's in knowledges/vedia.json
BASE_CONFIG = ROOT / "vedia.json"
CONFIG = KNOWLEDGES / "vedia.json"
BASE_KEYS = {"max_actions_per_task", "commit_trailers"}
KNOWLEDGE_HOOKS = VEDIA_DIR / "githooks"
# Knowledge shared between projects. vedia tracks it; SHARED_CONDITION says what may go there, declared before writing
SHARED = ROOT / "shared"
SHARED_SUBJECTS = ["Claude Code itself", "the AI under these rules", "the rules themselves"]
SHARED_CONDITION = (
    "The shared knowledge (shared/) holds only knowledge about one of these themselves: "
    "(1) Claude Code itself (how its hooks, permissions, modes, tools, subagents and so on behave), "
    "(2) the AI under these rules (how the AI behaves under them), "
    "(3) the rules themselves (vedia/'s code and WORKFLOW.md, the hook settings, vedia's layout). "
    "What is merely related to them (tools, libraries or OS behavior a product or subject uses, the host's environment, "
    "knowledge of the subject, knowledge that might be reused elsewhere) goes in knowledges/. "
    "It lives in vedia's repository, so it is written in English"
)
# The rules are every file vedia tracks except the shared knowledge. Changing them is not forbidden;
# the AI is reminded to ask the user before it does
RULE_ENTRIES = [".gitignore", ".claude", "CLAUDE.md", "README.md", "vedia", "vedia.json"]
RULES_NOTICE = (
    "This changes the rules (vedia/, CLAUDE.md, README.md, .claude/, vedia.json, .gitignore). "
    "Before changing the rules, tell the user what will change and why, and get their agreement. "
    "When the user asked for it, or already agreed, run it again (inside this top-level task, it will not stop again)"
)
SHARE_USAGE = f'python3 vedia/vedia.py share --subject "{"|".join(SHARED_SUBJECTS)}" --reason "what it is knowledge about"'
# vedia itself and the products share one set of hooks: their commits are made the same way
COMMIT_HOOKS = VEDIA_DIR / "commit-hooks"
ROOT_HOOKS = "vedia/commit-hooks"
CLI = "python3 vedia/vedia.py"

WORLD_SECTIONS = ["Role and design", "Specification", "Implementation", "Exceptions and environments", "Unknowns"]
CLAIM_STATES = {"hypothesis", "confirmed", "refuted"}
STRONG_KINDS = {"rep", "src", "spec"}
COMPARISONS = {"match", "mismatch", "inconclusive"}
START_FIELDS = ["time", "premise", "hypothesis", "prediction"]
END_FIELDS = ["time", "result", "comparison", "evidence", "update"]
HYPOTHESIS_FIELDS = ["hypothesis", "fails if"]

FIELD = re.compile(r"^- ([^:\n]+?):[ \t]*(.*)$", re.M)
EVENT = re.compile(r"^## (start|wait|share|end) (T-\d{4}(?:\.\d+)*)(?:: (.*))?$", re.M)
CLAIM = re.compile(r"^- (W-\d{3}) \(([^)]*)\): (.+)$")
CLAIM_LIKE = re.compile(r"^- W-\d+(?:[\s:(]|$)")
CLAIM_FIELD = re.compile(r"^  - ([^:\n]+?):[ \t]*(.*)$")
# References are separated by commas, ASCII or ideographic
EVIDENCE_REF = re.compile(r"\b(rep|src|spec|task|ref):([^\s,\u3001]+)")
# The task behind a claim: "T-0057.2", or "windows-execution/T-0057.2" for a task of another project
TASK_REF = re.compile(r"(?:([\w.-]+)/)?(T-\d{4}(?:\.\d+)*)")
SRC = re.compile(r"^([\w.-]+)@([^:]+):([^#]+)(?:#(.+))?$")
# A claim of the shared knowledge is written "shared:W-003"
CLAIM_REF = re.compile(r"(?:shared:)?W-\d{3}\b")
# A commit to knowledges/ names the top-level task it records
TRAILER = re.compile(r"^Task: (T-\d{4}|none \(.+\))$", re.M)
COMMIT_SUBJECT = re.compile(r"(feat|fix|docs|test|refactor|build|ci|chore|perf|style|revert)(\([a-z0-9][a-z0-9,._/-]*\))?!?: [^A-Z\s].*[^.\s]")
CO_AUTHOR = re.compile(r"Co-Authored-By: Claude[^<>\n]* <noreply@anthropic\.com>")
# What tools ask the AI to add to a message, such as the URL of its session. A body line may wrap into "place: ...",
# so only a capitalized, hyphenated name counts as a line of its own kind
ADDED_LINE = re.compile(r"^(?!Co-Authored-By: )[A-Z][A-Za-z]*(?:-[A-Za-z]+)+: .*|https?://claude\.ai/\S*", re.M)
# The history of vedia and of products keeps nothing that points into the records
RECORD_REFERENCE = re.compile(r"\b(?:T-\d{4}|W-\d{3}|R-\d{4})\b|^Task:", re.M)
GIT_BYPASS = re.compile(r"\bgit\b[^\n;&|]*(?:--no-verify|core\.hooksPath|\bcommit\b[^\n;&|]*\s-n\b)")

# The commands that write or read the records run outside tasks too
FREE_COMMANDS = {"start", "end", "wait", "share", "status", "check", "init"}
# Subagents write no records, so they may only run the commands that read them
AGENT_COMMANDS = {"status", "check"}
# git subcommands that change the index, refs or remotes, which subagents may not run
GIT_WRITE = re.compile(
    r"\bgit\b(?:\s+(?:-[Cc]|--git-dir|--work-tree|--namespace)\s+\S+|\s+-\S+)*\s+"
    r"(?:add|am|apply|branch|checkout|cherry-pick|commit|commit-tree|filter-branch|merge|mv|notes|pull|push|rebase|"
    r"replace|reset|restore|revert|rm|stash|switch|tag|update-index|update-ref|worktree)\b"
)
VEDIA_CALL = re.compile(r"(?<![\w-])vedia\.py\b")
WRITE_TOOLS = {"Edit", "Write", "NotebookEdit"}
READ_TOOLS = {"Read", "Grep", "Glob"}
FREE_READ = [KNOWLEDGES, SHARED, VEDIA_DIR, ROOT / "CLAUDE.md", BASE_CONFIG]
# Files and directories about the AI, which a product must not hold
AI_ENTRIES = {"CLAUDE.md", "CLAUDE.local.md", ".claude", ".vedia", "knowledges", "vedia", "tasks", "vedia.json"}
# Tools that hand work to others rather than observe
DELEGATION_TOOLS = {"Agent", "Workflow"}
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
UNDERSTANDING_USAGE = (f'{CLI} wait --for "whether to change understanding.md as proposed" '
                       '--understanding "the proposed change to understanding.md, or that it stays as it is"')
TEMPLATES = {
    INSTRUCTIONS: "# Instructions\n\nWhat this project wants the AI told in every session, besides vedia's rules.\n",
    UNDERSTANDING: ("# Understanding\n\nWhat every task needs to know about the project: the decisions that hold for all of its work, "
                    "each with what would show it is not kept. Changed only with the user's agreement.\n"),
    DECISIONS: ("# Decisions\n\nDesigns and specifications decided in discussions with the user, as they stand now. "
                "A decision made again replaces the old one.\n"),
    CONFIG: json.dumps({
        "name": ROOT.name,
        "product_dirs": [],
        "versions": {},
        "trial": {"env": {}, "guard_paths": []},
        "sources": {},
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
SHARED_STORE = Store("shared:", ROOT, SHARED / "world-model", SHARED / "reproductions",
                     lambda: json.loads((SHARED / "vedia.json").read_text()))


def git(*args, repo=ROOT, stdin=None):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, input=stdin)


def sh(command):
    """Runs a command from the settings at the root of the clone, wherever vedia was called from."""
    return subprocess.run(command, shell=True, cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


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


def premise_ranges(premises, claims):
    """Show the scope each premise was checked in, to compare with the conditions the task relies on."""
    if not premises:
        return ""
    lines = [f"- {claim_id} ({claims[claim_id]['state']}): {claims[claim_id]['text']} / scope: {claims[claim_id]['fields'].get('scope')}"
             for claim_id in premises]
    return ("The premises, and the scope each was checked in:\n" + "\n".join(lines) +
            "\nCompare the conditions this task relies on (where the work happens, where what it makes is used) with the scopes. "
            "If it relies on a condition outside a scope, first check the claim under that condition in a subtask")


RECENT_HEADER = ("# Recent decisions\n\nDecisions of knowledges/decisions.md made during the open top-level task, "
                 "taken by vedia from the file's changes since knowledges/ was last committed. Emptied when the task ends.\n")


def decision_items(text):
    """The top-level items of a decisions document: a line starting with "- " and the indented lines under it."""
    items = []
    for line in text.splitlines():
        if line.startswith("- "):
            items.append(line)
        elif items and line.startswith("  ") and line.strip():
            items[-1] += "\n" + line
    return items


def write_recent():
    """Write what decisions.md gained and lost since HEAD, so the decisions of the work in progress survive a compaction."""
    if not DECISIONS.exists():
        return
    current = decision_items(DECISIONS.read_text())
    head = git("show", "HEAD:decisions.md", repo=KNOWLEDGES)
    before = decision_items(head.stdout) if head.returncode == 0 else []
    decided = [item for item in current if item not in before]
    gone = [item for item in before if item not in current]
    text = RECENT_HEADER
    if decided:
        text += "\n## Decided or changed\n\n" + "\n".join(decided) + "\n"
    if gone:
        text += "\n## Replaced or withdrawn\n\n" + "\n".join(gone) + "\n"
    if not RECENT.exists() or RECENT.read_text() != text:
        RECENT.write_text(text)


def changed_since_head(path):
    relative = path.relative_to(KNOWLEDGES).as_posix()
    tracked = git("ls-files", "--error-unmatch", relative, repo=KNOWLEDGES).returncode == 0
    return path.exists() and (not tracked or git("diff", "--quiet", "HEAD", "--", relative, repo=KNOWLEDGES).returncode != 0)


def understanding_answered(info, top, since=None):
    """Whether, in the top-level task, the AI proposed what to do with understanding.md after `since`
    (a file's last change) and the user spoke after that proposal."""
    last_prompt = load_state()["last_prompt"]
    for task_id, item in info.items():
        if task_id.split(".")[0] != top:
            continue
        for wait in item["waits"]:
            asked = datetime.fromisoformat(wait["time"])
            if (wait.get("understanding") and (since is None or since <= asked)
                    and last_prompt and asked < datetime.fromisoformat(last_prompt)):
                return True
    return False


def understanding_problem(info, top):
    """Why the top-level task cannot end yet: its decisions or the understanding changed, and the user was not asked.
    The understanding is written only after an answer, so its own change needs an answered proposal at any time,
    while a change of the decisions needs one made after it."""
    unasked = []
    if changed_since_head(DECISIONS):
        since = datetime.fromtimestamp(int(DECISIONS.stat().st_mtime)).astimezone()
        if not understanding_answered(info, top, since):
            unasked.append(DECISIONS.name)
    if changed_since_head(UNDERSTANDING) and not understanding_answered(info, top):
        unasked.append(UNDERSTANDING.name)
    if not unasked:
        return None
    return (f"{' and '.join(unasked)} changed in this task. Show the user what you propose for "
            f"understanding.md (or that it stays as it is), record it, and end after the user answers:\n{UNDERSTANDING_USAGE}")


def load_state():
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    return {"counts": {}, "last_prompt": None, "commits": {}, "transcripts": {}, **state}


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


# ---- world model ----

def read_world_model(store=PROJECT_STORE, texts=None):
    """Read the claims of a store's world model. With texts ({relative path: text}), read those instead of the files."""
    if texts is None:
        texts = {path.relative_to(store.base): path.read_text() for path in sorted(store.world_model.glob("*.md"))}
    claims, errors = {}, []
    for relative, text in texts.items():
        lines = text.splitlines()
        if not lines or not lines[0].startswith("# "):
            errors.append(f"{relative}: make the first line \"# <component>\"")
        if [line[3:].strip() for line in lines if line.startswith("## ")] != WORLD_SECTIONS:
            errors.append(f"{relative}: the headings must be {', '.join(WORLD_SECTIONS)}, in this order")
        claim = None
        for line in lines:
            match = CLAIM.match(line)
            if match:
                claim_id = store.prefix + match.group(1)
                if claim_id in claims:
                    errors.append(f"{claim_id}: the ID is used twice")
                claim = claims[claim_id] = {"state": match.group(2), "text": match.group(3), "file": relative, "store": store, "fields": {}}
                continue
            if CLAIM_LIKE.match(line):
                errors.append(f"{relative}: \"{line}\" is not in the form of a claim, \"- W-XXX (state): claim\"")
            field = CLAIM_FIELD.match(line) if claim else None
            if field:
                claim["fields"][field.group(1)] = field.group(2)
            else:
                claim = None
    return claims, errors


def all_claims():
    """The claims of the project's knowledge and of the shared knowledge together."""
    claims, errors = read_world_model(PROJECT_STORE)
    shared, shared_errors = read_world_model(SHARED_STORE)
    return {**claims, **shared}, errors + shared_errors


def head_claims(store):
    """The claims of the store's world model as of the last commit (HEAD) of the repository that tracks it."""
    if git("rev-parse", "--verify", "-q", "HEAD", repo=store.base).returncode:
        return {}
    directory = store.world_model.relative_to(store.base).as_posix()
    # Without -z, git quotes paths holding non-ASCII characters or spaces, with octal escapes
    names = git("ls-tree", "-z", "--name-only", "HEAD", f"{directory}/", repo=store.base).stdout.split("\0")
    return read_world_model(store, {Path(name): git("show", f"HEAD:{name}", repo=store.base).stdout
                                    for name in names if name.endswith(".md")})[0]


def task_ref(store, task_id):
    """How a claim's evidence refers to this task."""
    return task_id if store is PROJECT_STORE else f"{load_config()['name']}/{task_id}"


def observed_inputs(top_level, since):
    """The inputs of the tools the AI used itself (not through others) during a top-level task."""
    inputs = []
    for path in sorted(JOURNAL.glob("*.jsonl")):
        for line in path.read_text().splitlines():
            record = json.loads(line)
            task = record.get("task") or ""
            if (record.get("agent_id") or "input" not in record or record["tool"] in DELEGATION_TOOLS
                    or datetime.fromisoformat(record["time"]) < datetime.fromisoformat(since)):
                continue
            if task == top_level or task.startswith(top_level + "."):
                inputs.append(json.dumps(record["input"], ensure_ascii=False))
    return inputs


def locator(kind, value):
    """What must appear in a tool's input to say the evidence was observed: a src's path, a rep's ID, a spec's URL."""
    if kind == "src":
        match = SRC.match(value)
        return match.group(3) if match else None
    return value


class Evidence:
    """Check evidence against the settings and records of the store that holds the claim. Each reference is checked once."""

    def __init__(self, info):
        self.info = info
        self.project = load_config().get("name")
        self.contexts = {}
        self.cache = {}

    def context(self, store):
        if store.prefix not in self.contexts:
            config = store.config()
            self.contexts[store.prefix] = {"config": config, "versions": current_versions(config),
                                           "reproductions": reproduction_dirs(store), "revisions": {}}
        return self.contexts[store.prefix]

    def problems(self, store, kind, value):
        key = (store.prefix, kind, value)
        if key not in self.cache:
            self.cache[key] = getattr(self, f"_{kind}")(store, value)
        return self.cache[key]

    def _rep(self, store, value):
        context = self.context(store)
        directory = context["reproductions"].get(value)
        if directory is None:
            return [f"there is no reproduction {store.prefix}{value}"]
        path = directory / "evidence.json"
        if not path.exists():
            return [f"{store.prefix}{value} has not run. Run {CLI} trial {store.prefix}{value}"]
        record = json.loads(path.read_text())
        problems = []
        if record["inputs"] != input_hashes(directory):
            problems.append(f"the files of {store.prefix}{value} changed after it ran. Run trial again")
        if record["versions"] != context["versions"]:
            problems.append(f"{store.prefix}{value} ran with {record['versions']}, and now there is {context['versions']}. Run trial again")
        if not record["reproducible"]:
            problems.append(f"{store.prefix}{value} did not reproduce")
        if not record["guard_unchanged"]:
            problems.append(f"{store.prefix}{value} changed a guarded path while it ran")
        return problems

    def _task(self, store, value):
        match = TASK_REF.fullmatch(value)
        if not match:
            return [f"task:{value} is malformed"]
        name, task_id = match.groups()
        if name is None and store is SHARED_STORE:
            return [f"task:{value}: a shared claim names the project of its task (e.g. task:{self.project}/{value})"]
        if name is not None and name != self.project:
            # A task of another project cannot be looked up from this clone. A task is never strong evidence, so only its form is checked
            return []
        # end asks the claim to cite the task being ended, so open tasks count too
        return [] if task_id in self.info else [f"there is no task {value}"]

    def _src(self, store, value):
        match = SRC.match(value)
        if not match:
            return [f"src:{value} is malformed"]
        context = self.context(store)
        name, revision, path, symbol = match.groups()
        source = context["config"]["sources"].get(name)
        if source is None:
            return [f"the source {name} of src:{value} is not in the settings"]
        repo = ROOT / Path(source["repo"]).expanduser()
        if git("rev-parse", "--git-dir", repo=repo).returncode:
            return [f"the repository {repo} of src:{value} does not exist"]
        if git("cat-file", "-e", f"{revision}:{path}", repo=repo).returncode:
            return [f"the file of src:{value} is not in revision {revision}"]
        if symbol and git("grep", "-q", "-w", "-F", symbol, revision, "--", path, repo=repo).returncode:
            return [f"the symbol {symbol} of src:{value} is not in the file"]
        if name not in context["revisions"]:
            context["revisions"][name] = sh(source["current"])
        current = context["revisions"][name]
        if current != revision:
            diff = git("diff", "--quiet", revision, current, "--", path, repo=repo).returncode
            if diff == 1:
                return [f"src:{value} changed by the current revision {current}. Read it again and update the evidence"]
            if diff:
                return [f"src:{value}: the current revision {current} is not in the repository"]
        return []

    def _spec(self, store, value):
        return [] if re.match(r"https?://", value) else [f"spec:{value} is not a URL"]

    _ref = _spec

    def claim_problems(self, claim):
        """The problems with a claim's evidence, including whether its strong evidence holds."""
        basis = claim["fields"].get("evidence", "")
        refs = EVIDENCE_REF.findall(basis)
        problems = [] if refs or basis.startswith("none") else ["the evidence has no reference. Without one, write none (where it came from)"]
        strong = False
        for kind, value in refs:
            found = self.problems(claim["store"], kind, value)
            problems += found
            strong |= kind in STRONG_KINDS and not found
        if claim["state"] in {"confirmed", "refuted"} and not strong:
            problems.append(f"a {claim['state']} claim needs valid rep, src or spec evidence")
        return problems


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
    store = SHARED_STORE if args.shared else PROJECT_STORE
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
    store = SHARED_STORE if args.reproduction.startswith(SHARED_STORE.prefix) else PROJECT_STORE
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
    guards = [ROOT / Path(path).expanduser() for path in config["trial"]["guard_paths"]]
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


def shared_problems():
    """shared/ may hold only vedia.json, world-model documents and reproductions."""
    problems = []
    for path in sorted(SHARED.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        parts = path.relative_to(SHARED).parts
        if (parts == ("vedia.json",) or (parts[0] == "world-model" and len(parts) == 2 and path.suffix == ".md")
                or (parts[0] == "reproductions" and len(parts) >= 3 and re.match(r"R-\d{4}-", parts[1]))):
            continue
        problems.append(f"shared/{'/'.join(parts)}: shared/ holds only vedia.json, world-model documents and reproductions")
    return problems


def is_vedia(repo):
    """Whether a product is vedia itself, developed as a product."""
    return (repo / "vedia/vedia.py").exists()


def rule_files():
    """The rules in force, and those of vedia itself when it is developed as a product."""
    repos = [ROOT, *(repo for repo in (ROOT / name for name in load_config()["product_dirs"]) if is_vedia(repo))]
    return [repo / entry for repo in repos for entry in RULE_ENTRIES]


def product_problems(name):
    repo = ROOT / name
    problems = nested_repo_problems(repo, f"the product {name}", str(COMMIT_HOOKS))
    # The files about the AI are what vedia itself is made of
    if not independent(repo) or is_vedia(repo):
        return problems
    present = {line.split("/")[0] for line in git("ls-files", "--cached", "--others", "--exclude-standard", repo=repo).stdout.splitlines()}
    problems += [f"the product {name} holds {entry}, a file about the AI" for entry in sorted(present & AI_ENTRIES)]
    return problems


def config_problems():
    project = json.loads(CONFIG.read_text())
    problems = [f"knowledges/vedia.json holds vedia's setting {key}. Put it in vedia.json" for key in sorted(BASE_KEYS & project.keys())]
    if not project.get("name"):
        problems.append("knowledges/vedia.json has no name (the project's name)")
    return problems


def check():
    """Return what in the records breaks the rules."""
    events, info, _, errors = tasks()
    claims, world_errors = all_claims()
    errors += world_errors
    evidence = Evidence(info)
    if git("config", "core.hooksPath").stdout.strip() != ROOT_HOOKS:
        errors.append(f"vedia's git hooks are off. Run {CLI} init")
    errors += nested_repo_problems(KNOWLEDGES, "knowledges/", str(KNOWLEDGE_HOOKS))
    errors += config_problems()
    errors += shared_problems()
    for name in load_config()["product_dirs"]:
        errors += product_problems(name)
    for claim_id, claim in claims.items():
        errors += [f"{claim_id}: \"{name}\" is missing" for name in ("evidence", "scope") if not claim["fields"].get(name)]
        if claim["state"] not in CLAIM_STATES:
            errors.append(f"{claim_id}: the state \"{claim['state']}\" is not one of {', '.join(sorted(CLAIM_STATES))}")
        errors += [f"{claim_id}: {problem}" for problem in evidence.claim_problems(claim)]
    errors += [f"{event['id']}: the premise {claim_id} is not in the world model"
               for event in events if event["kind"] == "start"
               for claim_id in CLAIM_REF.findall(event["fields"].get("premise", "")) if claim_id not in claims]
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
    claims, _ = all_claims()
    premise = single_line(args.premise)
    premises = CLAIM_REF.findall(premise)
    if not premises and not premise.startswith("none"):
        return fail("--premise takes the IDs of world-model claims (e.g. W-001, W-003), or none")
    missing = [claim_id for claim_id in premises if claim_id not in claims]
    if missing:
        return fail(f"The premise {', '.join(missing)} is not in the world model")
    evidence = Evidence(info)
    stale = {claim_id: evidence.claim_problems(claims[claim_id]) for claim_id in premises if claims[claim_id]["state"] != "hypothesis"}
    stale = {claim_id: problems for claim_id, problems in stale.items() if problems}
    if stale:
        details = "\n".join(f"- {claim_id}: {'; '.join(problems)}" for claim_id, problems in stale.items())
        return fail(f"A claim whose evidence no longer holds cannot be a premise. Check the claim again in a task first:\n{details}")
    committed = load_state()["commits"].get(stack[-1]) if stack else None
    if committed:
        return fail(f"{stack[-1]} has already committed {committed}, so it cannot have subtasks. A task larger than expected is split "
                    "before it commits. End it, and do the rest as the next task")
    if stack:
        task_id = f"{stack[-1]}.{info[stack[-1]]['children'] + 1}"
    else:
        task_id = f"T-{max((int(path.stem[2:]) for path in task_files()), default=0) + 1:04d}"
    fields = {"time": now()}
    if args.request:
        fields["request"] = args.request
    fields.update({"premise": premise, "hypothesis": args.hypothesis, "prediction": args.prediction})
    append_event(task_id, "start", single_line(args.title), fields)
    blocks = [block for block in (premise_ranges(list(dict.fromkeys(premises)), claims), recommendations()) if block]
    print(f"Started {task_id}. When the work is done, compare the result with the prediction, update what is understood, and end it:\n"
          f"{END_USAGE}" + "".join(f"\n{block}" for block in blocks))
    return 0


def cmd_wait(args):
    _, _, stack, errors = tasks()
    if errors or not stack:
        return fail("\n".join(errors) or "No task is open")
    fields = {"time": now(), "waiting for": args.waiting_for}
    if args.understanding:
        fields["understanding"] = args.understanding
    append_event(stack[-1], "wait", None, fields)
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
    if args.comparison == "mismatch" and not updated and not update.startswith("none (mistake"):
        return fail("The result does not match the prediction, but nothing was updated. Update the world model, or start a subtask that "
                    "finds the cause. If the cause was a mistake in the work, write none (mistake: what it was)")
    claims, _ = all_claims()
    for claim_id in updated:
        if claim_id not in claims:
            return fail(f"The updated claim {claim_id} is not in the world model")
        reference = task_ref(claims[claim_id]["store"], task_id)
        if f"task:{reference}" not in claims[claim_id]["fields"].get("evidence", ""):
            return fail(f"Add task:{reference} to the evidence of {claim_id}, so it shows which task updated it")
    top = task_id.split(".")[0]
    # Whoever rewrote the world model, and however, every change is owned as an update of some task
    declared = set(updated) | {
        claim_id for item_id, item in info.items() if item_id.split(".")[0] == top and item["end"]
        for claim_id in CLAIM_REF.findall(item["end"].get("update", ""))
    }
    before = {**head_claims(PROJECT_STORE), **head_claims(SHARED_STORE)}
    undeclared = sorted(claim_id for claim_id, claim in claims.items() if before.get(claim_id) != claim and claim_id not in declared)
    removed = sorted(set(before) - set(claims))
    if undeclared or removed:
        return fail("\n".join(
            ([f"{', '.join(undeclared)} of the world model changed since HEAD, but no task of this request lists it as updated. "
              "Check it yourself and list it in --update, or put it back"] if undeclared else []) +
            ([f"{', '.join(removed)} of the world model was removed. Do not remove claims; make them refuted"] if removed else [])))
    inputs = observed_inputs(top, info[top]["start"]["time"])
    for claim_id in updated:
        claim = claims[claim_id]
        strong = [(kind, value) for kind, value in EVIDENCE_REF.findall(claim["fields"].get("evidence", "")) if kind in STRONG_KINDS]
        # Without any strong evidence, check() reports it below
        if claim["state"] not in {"confirmed", "refuted"} or not strong:
            continue
        if not any((found := locator(kind, value)) and any(found in text for text in inputs) for kind, value in strong):
            return fail(f"To make {claim_id} {claim['state']}, observe at least one of its rep, src or spec evidence yourself in this request. "
                        "A subagent's report, or evidence only named in instructions, does not count. Open the file, the reproduction or the URL yourself")
    problems = check()
    if problems:
        return fail("The records break the rules, so the task cannot end:\n" + "\n".join(problems))

    fields = {"time": now(), "result": args.result, "comparison": args.comparison,
              "evidence": single_line(args.evidence), "update": update}
    commit = load_state()["commits"].get(task_id)
    if commit:
        fields["commit"] = commit
    agents = agent_summary(task_id)
    if agents:
        # The result may hold what subagents reported, and the record shows it
        fields["subagents"] = agents
    if "." not in task_id:
        problem = understanding_problem(info, task_id)
        if problem:
            return fail(problem)
        uncommitted = uncommitted_changes()
        if uncommitted and not args.no_commit:
            return fail("There are uncommitted changes:\n" + "\n".join(f"- {path}" for path in uncommitted) +
                        "\nCommit each checked change in its own task. Only when the user does not want it committed, end with --no-commit \"reason\"")
        if uncommitted:
            fields["uncommitted changes"] = ", ".join(uncommitted)
            fields["why not committed"] = args.no_commit
    append_event(task_id, "end", None, fields)
    with locked_state() as state:
        state["counts"].pop(task_id, None)
        state["commits"].pop(task_id, None)
        state.get("rule_notices", {}).pop(task_id, None)
    if "." in task_id:
        print(f"Ended {task_id}; back in {task_id.rsplit('.', 1)[0]}. Draw the next hypothesis from what was just understood, "
              "and start it as a subtask, or end the parent")
        return 0
    title, request = info[task_id]["title"], info[task_id]["start"]["request"]
    # The decisions of this task become part of decisions.md as committed, so nothing is recent any more
    RECENT.write_text(RECENT_HEADER)
    git("add", "-A", repo=KNOWLEDGES)
    result = git("commit", "-q", "-F", "-", stdin=commit_message(title, request, args.result, task_id), repo=KNOWLEDGES)
    if result.returncode:
        return fail(f"Ended {task_id}, but committing knowledges/ failed. Fix the cause and commit:\n{result.stderr}")
    print(f"Ended and committed {task_id}. Report the result and what is now understood to the user")
    return 0


def uncommitted_changes():
    """Changes left uncommitted in vedia itself and in the products."""
    repos = [("", ROOT)] + [(f"{name}/", ROOT / name) for name in load_config()["product_dirs"]]
    return [f"{label}{line[3:]}" for label, repo in repos for line in git("status", "--porcelain", repo=repo).stdout.splitlines()]


def agent_record(agent_id):
    path = AGENTS / f"{agent_id}.json"
    return json.loads(path.read_text()) if re.fullmatch(r"[\w-]+", agent_id) and path.exists() else None


def agent_summary(task_id):
    types = Counter(
        record["agent_type"] or "unknown"
        for record in (json.loads(path.read_text()) for path in sorted(AGENTS.glob("*.json")))
        if record["task"] and (record["task"] == task_id or record["task"].startswith(task_id + "."))
    )
    return ", ".join(f"{name} x{count}" for name, count in sorted(types.items()))


def commit_message(title, request, result, task_ref):
    trailers = load_config()["commit_trailers"]
    lines = [title, "", f"Request: {request}", f"Result: {result}", "", f"Task: {task_ref}"]
    return "\n".join(lines + (["", *trailers] if trailers else [])) + "\n"


def cmd_share(args):
    """Before writing shared knowledge, declare which of the three it is knowledge about. The declaration is recorded."""
    _, _, stack, errors = tasks()
    if errors or not stack:
        return fail("\n".join(errors) or "No task is open")
    if args.subject not in SHARED_SUBJECTS:
        return fail(f"--subject is one of: {', '.join(SHARED_SUBJECTS)}. {SHARED_CONDITION}")
    append_event(stack[-1], "share", None, {"time": now(), "subject": args.subject, "reason": args.reason})
    print(f"Declared in {stack[-1]} that shared knowledge about {args.subject} will be written. shared/ can be written while this task is open")
    return 0


def declared_share(info, stack):
    return any(info[task_id]["shares"] for task_id in stack)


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
    message = Path(args.path).read_text()
    if not TRAILER.search(message):
        return fail("The commit message needs \"Task: T-XXXX\" or \"Task: none (reason)\"")
    added = ADDED_LINE.search(message)
    if added:
        return fail(f"Leave this out of the commit message: {added.group()}")
    return 0


def cmd_init(_args=None):
    """Set up knowledges/ and turn the git hooks on. Run after cloning, and after changing product_dirs."""
    if not independent(KNOWLEDGES):
        KNOWLEDGES.mkdir(exist_ok=True)
        git("init", "-q", repo=KNOWLEDGES)
    for directory in (TASKS, PROJECT_STORE.world_model, REPRODUCTIONS):
        directory.mkdir(parents=True, exist_ok=True)
    for path, content in {**TEMPLATES, RECENT: RECENT_HEADER}.items():
        if not path.exists():
            path.write_text(content)
    # The hooks of the inner repositories are only pointed to from their .git/config; nothing is put in their trees
    hooks = ([(ROOT, ROOT_HOOKS), (KNOWLEDGES, str(KNOWLEDGE_HOOKS))]
             + [(ROOT / name, str(COMMIT_HOOKS)) for name in load_config()["product_dirs"]])
    return max(git("config", "core.hooksPath", path, repo=repo).returncode for repo, path in hooks)


# ---- commits of vedia itself and of products ----

def repo_label(repo):
    return "vedia" if repo.resolve() == ROOT.resolve() else repo.resolve().relative_to(ROOT.resolve()).as_posix()


def cmd_review(args):
    if args.repo != "." and args.repo not in load_config()["product_dirs"]:
        return fail(f"{args.repo} is not in product_dirs of knowledges/vedia.json. For vedia itself, give .")
    repo = ROOT / args.repo
    diff = git("diff", "--cached", "--stat", "--patch", repo=repo).stdout
    if not diff:
        return fail(f"Nothing is staged. Add the files to commit with git -C {args.repo} add <paths> first")
    tree = git("write-tree", repo=repo).stdout.strip()
    REVIEWS.mkdir(parents=True, exist_ok=True)
    (REVIEWS / tree).write_text(now() + "\n")
    print(diff, end="")
    print(f"\nCheck this diff, then commit. If the staged files change, run {CLI} review {args.repo} again")
    return 0


def committing_task():
    """The task a commit belongs to, or why there is none: only a task without subtasks commits."""
    _, info, stack, errors = tasks()
    if errors:
        return None, "The task records break the rules:\n" + "\n".join(errors)
    if not stack:
        return None, "No task is open. A commit is made inside the task that made and checked the change"
    if info[stack[-1]]["children"]:
        return None, (f"{stack[-1]} has subtasks, so it cannot commit. Only a task without subtasks commits; "
                      "make the change in a subtask of its own")
    return stack[-1], None


def cmd_commit_pre_commit(_args=None):
    """What is committed (the index, not the working tree) must be the checked diff, in English, by a task without subtasks."""
    repo = Path.cwd()
    _, problem = committing_task()
    problems = [problem] if problem else []
    tree = git("write-tree", repo=repo).stdout.strip()
    head = git("rev-parse", "--verify", "-q", "HEAD^{tree}", repo=repo).stdout.strip() or git("hash-object", "-t", "tree", "/dev/null", repo=repo).stdout.strip()
    # A commit that changes no content (an empty one, a message fix) has no diff to check
    if tree != head and not (REVIEWS / tree).exists():
        target = "." if repo_label(repo) == "vedia" else repo_label(repo)
        problems.append(f"This diff was not checked. Show it with {CLI} review {target}, check it, then commit")
    staged = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z", repo=repo).stdout.split("\0")
    non_ascii = []
    for path in filter(None, staged):
        data = subprocess.run(["git", "show", f":{path}"], capture_output=True, check=True).stdout
        if b"\0" in data[:8000]:
            continue  # binary, judged as git does
        lines = [number for number, line in enumerate(data.splitlines(), 1) if not line.isascii()]
        if lines:
            non_ascii.append(f"{path}:{lines[0]}")
    if non_ascii:
        problems.append("Code, comments and documents are written in English. These have non-ASCII characters:\n"
                        + "\n".join(f"- {problem}" for problem in non_ascii))
    if repo.resolve() == ROOT.resolve():
        shared = [path for path in git("diff", "--cached", "--name-only", repo=repo).stdout.splitlines() if path.startswith("shared/")]
        _, info, stack, errors = tasks()
        if shared and not errors and not declared_share(info, stack):
            problems.append("The shared knowledge changed without a declaration:\n" + "\n".join(f"- {path}" for path in shared) +
                            f"\n{SHARED_CONDITION}. If it qualifies, declare it ({SHARE_USAGE}); if not, put it back")
    return fail("\n".join(problems)) if problems else 0


def cmd_commit_prepare_msg(_args=None):
    """A task commits once, so only its own commit at the tip may be amended. git tells no hook about --amend,
    so a second commit on top of it gets through here and is undone after it is made."""
    task, _ = committing_task()
    committed = load_state()["commits"].get(task) if task else None
    if not committed:
        return 0
    repo = Path.cwd()
    if committed == f"{repo_label(repo)}@{git('rev-parse', 'HEAD', repo=repo).stdout.strip()}":
        return 0
    return fail(f"{task} has already committed {committed}. A task commits once: do the next change as the next task")


def cmd_commit_msg_check(args):
    text = Path(args.path).read_text()
    message = "\n".join(line for line in text.splitlines() if not line.startswith("#")).strip()
    paragraphs = re.split(r"\n\s*\n", message)
    subject, body, last = paragraphs[0], paragraphs[1:-1], paragraphs[-1]
    problems = []
    if not COMMIT_SUBJECT.fullmatch(subject):
        problems.append("Make the subject one line, \"type(scope): subject\", lowercase and with no period (e.g. fix(parser): handle an empty input)")
    if not body:
        problems.append("Say in a body, between the subject and the last line, what was wrong and what changed how")
    if not CO_AUTHOR.fullmatch(last) or CO_AUTHOR.search("\n".join(body)):
        problems.append("End with a paragraph of one line and nothing else: Co-Authored-By: Claude <model> <noreply@anthropic.com>")
    for added in ADDED_LINE.finditer(text):
        problems.append(f"Leave this out: {added.group()}")
    if not message.isascii():
        problems.append("Write it in English")
    if RECORD_REFERENCE.search(message):
        problems.append("Leave out the IDs of tasks, claims and reproductions, and the Task: line")
    if problems:
        return fail("The commit message breaks the rules:\n" + "\n".join(f"- {problem}" for problem in problems))
    return 0


def cmd_commit_post_commit(_args=None):
    task, _ = committing_task()
    if not task:
        return 0
    repo = Path.cwd()
    head = git("rev-parse", "HEAD", repo=repo).stdout.strip()
    parent = git("rev-parse", "-q", "--verify", "HEAD^", repo=repo).stdout.strip()
    label = repo_label(repo)
    with locked_state() as state:
        if state["commits"].get(task) == f"{label}@{parent}":
            # Not an amend but a second commit of the task: put its changes back in the index
            git("reset", "-q", "--soft", "HEAD^", repo=repo)
            print(f"{task} has already committed {label}@{parent}, so this second commit was undone and its changes are staged again. "
                  "A task commits once: amend that commit (git commit --amend), or do this change as the next task", file=sys.stderr)
            return 1
        state["commits"][task] = f"{label}@{head}"
    return 0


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


def agent_denial(tool, command, targets):
    """Why a subagent may not do this, or None."""
    if VEDIA_CALL.search(command) and vedia_command(command) not in AGENT_COMMANDS:
        return (f"A subagent may run only status and check of {CLI}. Only the AI that started it writes the records and checks "
                "diffs. Report what you found so far")
    if GIT_WRITE.search(command):
        return "A subagent cannot change git's index, refs or remotes; only the AI that started it commits. Reading (status, diff, log, show) works"
    products = [ROOT / name for name in load_config()["product_dirs"]]
    if tool in WRITE_TOOLS and not any(within(target, products) for target in targets):
        return (f"A subagent writes only inside the product directories ({', '.join(str(path) for path in products) or 'none'}). "
                "The AI that started it writes everything else")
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
    agent_id = payload.get("agent_id")
    if GIT_BYPASS.search(command):
        return deny("Getting around git hooks is not allowed. Fix what the hook reports")
    if agent_id and (reason := agent_denial(tool, command, targets)):
        return deny(reason)
    if vedia_command(command) in (AGENT_COMMANDS if agent_id else FREE_COMMANDS):
        return 0
    if tool in WRITE_TOOLS and any(within(target, [TASKS]) for target in targets):
        return deny(f"Task records are not edited directly. Write them with {CLI} start / wait / end")
    if tool in WRITE_TOOLS and any(target.name == "evidence.json" for target in targets):
        return deny(f"evidence.json is not edited directly. {CLI} trial records it")
    if tool in READ_TOOLS and targets and all(within(target, FREE_READ) for target in targets):
        return 0
    if tool in WRITE_TOOLS and any(within(target, rule_files()) for target in targets):
        # Not forbidden: the first time in each top-level task, stop once so the AI asks the user first
        _, _, stack, _ = tasks()
        if stack:
            with locked_state() as state:
                notices = state.setdefault("rule_notices", {})
                first = stack[0] not in notices
                notices.setdefault(stack[0], now())
            if first:
                return deny(RULES_NOTICE)
    if tool in WRITE_TOOLS and UNDERSTANDING.resolve() in targets:
        _, info, stack, _ = tasks()
        if not stack or not understanding_answered(info, stack[0]):
            return deny(f"understanding.md changes only with the user's agreement. Propose the change first:\n{UNDERSTANDING_USAGE}")
    if tool in WRITE_TOOLS and any(within(target, [SHARED]) for target in targets):
        _, info, stack, _ = tasks()
        if not declared_share(info, stack):
            return deny(f"{SHARED_CONDITION}. If it qualifies, declare what it is knowledge about before writing:\n{SHARE_USAGE}")
    _, _, stack, errors = tasks()
    if errors:
        return deny("The task records break the rules. Fix them before working:\n" + "\n".join(errors))
    if agent_id:
        # A subagent's work is part of the work of the task that started it, and is not counted as its actions
        record = agent_record(agent_id)
        if record is None:
            return deny(f"There is no record of this subagent's start. Set up the SubagentStart hook ({CLI} init)")
        if record["task"] not in stack:
            return deny(f"The task that started this subagent ({record['task'] or 'none'}) has ended. Stop, and report what you observed so far")
        return 0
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


def cmd_subagent_start(_args=None):
    payload = json.load(sys.stdin)
    _, _, stack, _ = tasks()
    AGENTS.mkdir(parents=True, exist_ok=True)
    record = {"task": stack[-1] if stack else None, "agent_type": payload.get("agent_type", ""), "started": now()}
    (AGENTS / f"{payload['agent_id']}.json").write_text(json.dumps(record, ensure_ascii=False))
    products = ", ".join(load_config()["product_dirs"]) or "none"
    # The AI's hypothesis is not passed on, so the subagent does not lean toward confirming it
    brief = (
        "You are a subagent started by the AI, doing part of the work of one of its tasks. "
        f"These are refused: commands of {CLI} other than status and check, writing files outside the product directories ({products}), "
        "and changing git's index, refs or remotes. "
        "Once the task that started you ends, everything is refused; then report what you have so far. "
        "In the report, separate what you observed yourself (the paths and lines you read, the commands you ran and their output) "
        "from what you infer. The AI does not take the report as true, and checks its evidence itself."
    )
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SubagentStart", "additionalContext": brief}}, ensure_ascii=False))
    return 0


def cmd_prompt(_args=None):
    payload = json.load(sys.stdin)
    write_recent()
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
        f"- declare shared knowledge before writing it: {SHARE_USAGE}",
        f"- see the open tasks: {CLI} status",
        "",
        "## Open tasks",
        *([f"- {task_id} {info[task_id]['title']}" for task_id in stack] or ["- none"]),
        "",
        # Claude Code keeps a hook's output only up to 10,000 characters, so the claims themselves are not listed here.
        # A task's premises show their claims when it starts
        "## World model (read a document when a task deals with its thing)",
    ]
    claims, _ = all_claims()
    counts = Counter(str(claim["file"]) for claim in claims.values())
    lines += [f"- {path}: {count} claim{'' if count == 1 else 's'}" for path, count in sorted(counts.items())] or ["- none"]
    lines += ["", "Decisions made with the user are in knowledges/decisions.md; read it when a task touches what it decides"]
    return lines


def cmd_session_start(_args=None):
    payload = json.load(sys.stdin)
    # The rules are loaded now, so this tells which version of them the conversation that follows was under
    write_journal([{"time": now(), "session": payload["session_id"], "event": "SessionStart", "source": payload["source"],
                    "vedia": git("describe", "--always", "--dirty", "--exclude", "*").stdout.strip()}])
    save_conversations(payload["transcript_path"])
    print("\n".join(session_lines()))
    return 0


def write_journal(records):
    JOURNAL.mkdir(parents=True, exist_ok=True)
    for record in records:
        with open(JOURNAL / f"{record['time'][:10]}.jsonl", "a") as journal:
            journal.write(json.dumps(record, ensure_ascii=False) + "\n")


def said(row):
    """What a transcript row says, as journal records. Tool calls are left out, since cmd_journal records them."""
    if row.get("attachment", {}).get("type") == "queued_command":
        # A message sent while the AI was working
        source, speaker, content = row["attachment"], "user", row["attachment"]["prompt"]
    elif row.get("type") in {"user", "assistant"}:
        source, speaker, content = row, row["type"], row["message"]["content"]
    else:
        return []
    # Claude Code also speaks as the user: a hook's feedback, the summary of a compaction, a completion notice
    if source.get("isMeta") or source.get("isCompactSummary") or (source.get("origin") or {}).get("kind", "human") != "human":
        speaker = "claude-code"
    texts = [content] if isinstance(content, str) else [block["text"] for block in content if block["type"] == "text"]
    time = datetime.fromisoformat(row["timestamp"]).astimezone().isoformat(timespec="milliseconds")
    model = {"model": row["message"]["model"]} if speaker == "assistant" else {}
    return [{"time": time, "session": row["sessionId"], "speaker": speaker, **model, "text": text} for text in texts]


def save_conversations(transcript):
    """Copy what was said since the last time from Claude Code's transcripts to the journal, in the original wording.
    Claude Code does not keep transcripts for good. Going over every session of this clone, not only the current one,
    also gets what was left of a session that was cut off before its turn ended."""
    with locked_state() as state:
        for path in sorted(Path(transcript).parent.glob("*.jsonl")):
            with open(path, "rb") as file:
                file.seek(state["transcripts"].get(path.name, 0))
                # The last line may still be being written; leave it for the next time
                complete = file.read().rpartition(b"\n")[0]
            if complete:
                write_journal(record for line in complete.split(b"\n") for record in said(json.loads(line)))
                state["transcripts"][path.name] = state["transcripts"].get(path.name, 0) + len(complete) + 1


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
    write_recent()
    agent_id = payload.get("agent_id")
    if agent_id:
        task = (agent_record(agent_id) or {}).get("task")
    else:
        _, _, stack, _ = tasks()
        task = stack[-1] if stack else None
    write_journal([{
        "time": now(),
        "session": payload["session_id"],
        "task": task,
        "agent_id": payload.get("agent_id"),
        "agent_type": payload.get("agent_type"),
        "event": payload["hook_event_name"],
        "tool": payload["tool_name"],
        "input": truncate(payload["tool_input"]),
        "result": truncate(payload.get("tool_response", payload.get("error"))),
    }])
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
    save_conversations(payload["transcript_path"])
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
    end.add_argument("--no-commit", help="why changes are left uncommitted (only when the user does not want them committed)")
    end.set_defaults(handler=cmd_end)
    wait = commands.add_parser("wait", help="record that the innermost task waits for the user")
    wait.add_argument("--for", dest="waiting_for", required=True)
    wait.add_argument("--understanding", help="the proposed change to understanding.md, or that it stays as it is")
    wait.set_defaults(handler=cmd_wait)
    new_rep = commands.add_parser("new-rep", help="create a reproduction")
    new_rep.add_argument("name")
    new_rep.add_argument("--shared", action="store_true", help="make it a reproduction of the shared knowledge (shared/)")
    new_rep.set_defaults(handler=cmd_new_rep)
    trial = commands.add_parser("trial", help="run a reproduction twice and record what it showed")
    trial.add_argument("reproduction")
    trial.set_defaults(handler=cmd_trial)
    review = commands.add_parser("review", help="show the staged diff of a product (or of vedia itself, .) so it can be committed")
    review.add_argument("repo")
    review.set_defaults(handler=cmd_review)
    share = commands.add_parser("share", help="declare what shared knowledge is about before writing it")
    share.add_argument("--subject", required=True)
    share.add_argument("--reason", required=True)
    share.set_defaults(handler=cmd_share)
    commit_commit_msg = commands.add_parser("commit-commit-msg")
    commit_commit_msg.add_argument("path")
    commit_commit_msg.set_defaults(handler=cmd_commit_msg_check)
    commit_msg = commands.add_parser("commit-msg")
    commit_msg.add_argument("path")
    commit_msg.set_defaults(handler=cmd_commit_msg)
    for name, handler in [("status", cmd_status), ("check", cmd_check), ("init", cmd_init),
                          ("session-start", cmd_session_start), ("prompt", cmd_prompt), ("pre-tool", cmd_pre_tool),
                          ("subagent-start", cmd_subagent_start),
                          ("journal", cmd_journal), ("stop", cmd_stop),
                          ("commit-pre-commit", cmd_commit_pre_commit), ("commit-prepare-msg", cmd_commit_prepare_msg),
                          ("commit-post-commit", cmd_commit_post_commit)]:
        commands.add_parser(name).set_defaults(handler=handler)
    args = parser.parse_args()
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
