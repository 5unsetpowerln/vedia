#!/usr/bin/env python3
"""Check that vedia's rules actually stop what they forbid, in a throwaway project that depends on no subject."""
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

VEDIA_DIR = Path(__file__).resolve().parent
SECTIONS = "## Role and design\n## Specification\n{claims}## Implementation\n## Exceptions and environments\n## Unknowns\n"
CO_AUTHOR = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
SESSION = "Claude-Session: https://claude.ai/code/session_0123"
BASE_CONFIG = {"max_actions_per_task": 3, "commit_trailers": []}
SHARED_CONFIG = {"versions": {"tool": "echo tool-1"}, "trial": {"env": {}, "guard_paths": []}, "sources": {}}
CONFIG = {"name": "project", "product_dirs": [], "versions": {"tool": "echo tool-1"},
          "trial": {"env": {}, "guard_paths": []}, "sources": {}, "recommendations": []}


class Project:
    """A clone of vedia with its knowledges/, in a temporary directory."""

    def __init__(self, case):
        self.root = Path(tempfile.mkdtemp(prefix="vedia-test-"))
        self.knowledges = self.root / "knowledges"
        case.addCleanup(shutil.rmtree, self.root)
        shutil.copytree(VEDIA_DIR, self.root / "vedia", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(VEDIA_DIR.parent / ".gitignore", self.root / ".gitignore")
        self.write("vedia.json", json.dumps(BASE_CONFIG))
        self.write("shared/vedia.json", json.dumps(SHARED_CONFIG))
        self.git("init", "-q", "-b", "main")
        self.identify(self.root)
        assert self.vedia("init").returncode == 0
        self.identify(self.knowledges)
        self.write("knowledges/vedia.json", json.dumps(CONFIG))
        self.commit()

    def identify(self, repo):
        self.git("config", "user.name", "test", cwd=repo)
        self.git("config", "user.email", "test@example.invalid", cwd=repo)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or self.root), *args], check=True, capture_output=True, text=True)

    def vedia(self, *args, stdin=""):
        return subprocess.run([sys.executable, str(self.root / "vedia/vedia.py"), *args],
                              input=stdin, capture_output=True, text=True)

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def commit(self):
        for repo in (self.root, self.knowledges):
            self.git("add", "-A", cwd=repo)
            self.git("commit", "-q", "--no-verify", "--allow-empty", "-m", "base", cwd=repo)

    def start(self, request=None, premise="none"):
        args = ["start", "--title", "title", "--premise", premise, "--hypothesis", "it works", "--prediction", "ok is printed"]
        return self.vedia(*args, *(["--request", request] if request else []))

    def end(self, comparison="match", update="none (as predicted)", evidence="none"):
        return self.vedia("end", "--result", "ok was printed", "--comparison", comparison, "--update", update, "--evidence", evidence)

    def record(self, top="T-0001"):
        return (self.knowledges / "tasks" / f"{top}.md").read_text()

    def config(self, config):
        self.write("knowledges/vedia.json", json.dumps(config))

    def product(self, name="product"):
        """A product repository registered in the project's settings, with its hooks on."""
        repo = self.root / name
        repo.mkdir()
        self.git("init", "-q", "-b", "main", cwd=repo)
        self.identify(repo)
        (repo / "app.py").write_text("print('app')\n")
        self.git("add", "-A", cwd=repo)
        self.git("commit", "-q", "--no-verify", "-m", "base", cwd=repo)
        self.config({**CONFIG, "product_dirs": [name]})
        assert self.vedia("init").returncode == 0
        return repo

    def commit_change(self, repo, paths, subject="fix(app): print the name", review=True, amend=False, message=None):
        """Stage paths, check the diff with review, and commit through the hooks. A message replaces the whole one made from the subject."""
        message = message or f"{subject}\n\nThe body.\n\n{CO_AUTHOR}"
        cwd = self.root / repo
        self.git("add", *paths, cwd=cwd)
        if review:
            assert self.vedia("review", repo).returncode == 0
        return subprocess.run(["git", "-C", str(cwd), "commit", "-q", *(["--amend"] if amend else []), "-m", message],
                              capture_output=True, text=True)

    def claims(self, text, name="part.md"):
        self.write(f"knowledges/world-model/{name}", "# Part\n" + SECTIONS.format(claims=text))

    def shared_claims(self, text):
        self.write("shared/world-model/claude-code.md", "# Claude Code\n" + SECTIONS.format(claims=text))

    def share(self, subject="Claude Code itself"):
        return self.vedia("share", "--subject", subject, "--reason", "it is how Claude Code's hooks behave")

    def observe(self, tool_name, agent_id=None, **tool_input):
        """Send the journal hook what Claude Code sends after a tool call."""
        payload = {"hook_event_name": "PostToolUse", "tool_name": tool_name, "tool_input": tool_input, "tool_response": {}}
        return self.hook("journal", {**payload, **({"agent_id": agent_id} if agent_id else {})})

    def source(self, versions):
        """A git repository with one tagged commit per version ({tag: {file: text}})."""
        source = self.root / "source"
        source.mkdir()
        self.git("init", "-q", cwd=source)
        self.identify(source)
        for tag, files in versions.items():
            for name, text in files.items():
                (source / name).write_text(text)
            self.git("add", "-A", cwd=source)
            self.git("commit", "-q", "-m", tag, cwd=source)
            self.git("tag", tag, cwd=source)
        return source

    def reproduction(self, script="echo ok", expected="ok"):
        directory = self.root / self.vedia("new-rep", "sample").stdout.split()[0]
        (directory / "hypothesis.md").write_text("- hypothesis: ok is printed\n- fails if: ok is not printed\n")
        (directory / "expected.txt").write_text(expected + "\n")
        (directory / "run.sh").write_text(script + "\n")
        return directory

    def evidence(self, directory):
        return json.loads((directory / "evidence.json").read_text())

    def hook(self, event, payload):
        common = {"session_id": "s1", "source": "startup", "transcript_path": str(self.root / ".vedia/transcripts/s1.jsonl")}
        return subprocess.run([sys.executable, str(self.root / "vedia/hook.py"), event],
                              input=json.dumps({**common, **payload}), capture_output=True, text=True)

    def transcribe(self, *rows, session="s1", end="\n"):
        """Write rows to a session's transcript as Claude Code does."""
        path = self.root / f".vedia/transcripts/{session}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as transcript:
            transcript.write("\n".join(json.dumps({"timestamp": "2026-01-02T03:04:05.678Z", "sessionId": session, **row}) for row in rows) + end)

    def journal(self):
        return [json.loads(line) for path in sorted((self.root / ".vedia/journal").glob("*.jsonl")) for line in path.read_text().splitlines()]

    def said(self):
        return [(record["speaker"], record["text"]) for record in self.journal() if "speaker" in record]

    def tool(self, name="Bash", agent_id=None, **tool_input):
        """Run the PreToolUse hook. Returns the reason when it refuses, or None."""
        payload = {"tool_name": name, "tool_input": tool_input or {"command": "ls"}, **({"agent_id": agent_id} if agent_id else {})}
        result = self.hook("pre-tool", payload)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if result.stdout.strip() else None

    def prompt(self, text="do it"):
        return self.hook("prompt", {"prompt": text})

    def stop(self, background_tasks=()):
        """Run the Stop hook. Returns its message when it blocks the turn's end, or None."""
        result = self.hook("stop", {"stop_hook_active": False, "background_tasks": list(background_tasks)})
        return json.loads(result.stdout)["reason"] if result.stdout.strip() else None


class TaskTest(unittest.TestCase):
    def setUp(self):
        self.project = Project(self)

    def test_tasks_nest_and_only_the_innermost_ends(self):
        project = self.project
        self.assertEqual(project.start(request="make it").returncode, 0)
        self.assertEqual(project.start().returncode, 0)
        self.assertEqual(project.start().returncode, 0)
        self.assertIn("Open: T-0001.1.1", project.vedia("status").stdout)
        for expected in ("T-0001.1.1", "T-0001.1", "T-0001"):
            self.assertEqual(project.end().returncode, 0)
            self.assertIn(f"## end {expected}", project.record())
        self.assertEqual(project.start(request="next").returncode, 0)
        self.assertIn("## start T-0002: title", project.record("T-0002"))

    def test_a_top_level_task_needs_a_request_and_a_subtask_must_not_have_one(self):
        project = self.project
        self.assertIn("--request", project.start().stderr)
        project.start(request="make it")
        self.assertIn("start a subtask without --request", project.start(request="another").stderr)

    def test_the_premise_is_claim_ids_or_none(self):
        result = self.project.start(request="make it", premise="what I think")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--premise", result.stderr)

    def test_ending_the_top_level_task_commits_knowledges_with_the_task(self):
        project = self.project
        project.start(request="make it")
        self.assertEqual(project.end().returncode, 0)
        message = project.git("log", "-1", "--format=%B", cwd=project.knowledges).stdout
        self.assertIn("Request: make it", message)
        self.assertIn("Task: T-0001", message)
        self.assertEqual(project.git("status", "--porcelain", cwd=project.knowledges).stdout, "")

    def test_no_update_needs_a_reason(self):
        project = self.project
        project.start(request="make it")
        self.assertIn("none (reason)", project.end(update="none").stderr)
        self.assertIn("--update", project.end(update="nothing").stderr)

    def test_a_mismatch_needs_an_update_or_the_mistake_that_caused_it(self):
        project = self.project
        project.start(request="make it")
        self.assertIn("Update the world model", project.end(comparison="mismatch").stderr)
        self.assertEqual(project.end(comparison="mismatch", update="none (mistake: ran the wrong command)").returncode, 0)

    def test_a_wait_is_recorded_on_the_innermost_task(self):
        project = self.project
        project.start(request="make it")
        project.start()
        self.assertEqual(project.vedia("wait", "--for", "whether it looks right").returncode, 0)
        self.assertIn("## wait T-0001.1\n", project.record())
        self.assertIn("- waiting for: whether it looks right", project.record())

    def test_records_are_only_appended_to(self):
        project = self.project
        project.start(request="make it")
        project.end()
        path = project.knowledges / "tasks/T-0001.md"
        path.write_text(path.read_text().replace("make it", "made something else"))
        self.assertIn("only appended to", project.vedia("check").stderr)

    def test_a_record_written_by_hand_out_of_order_is_reported(self):
        project = self.project
        project.write("knowledges/tasks/T-0001.md", "## end T-0001\n- time: 2026-01-01T00:00:00+00:00\n")
        self.assertIn("not the innermost open task", project.vedia("status").stderr)
        self.assertNotEqual(project.start(request="make it").returncode, 0)

    def test_a_knowledges_commit_must_name_its_task(self):
        project = self.project
        project.write("knowledges/note.md", "note\n")
        project.git("add", "note.md", cwd=project.knowledges)
        rejected = subprocess.run(["git", "-C", str(project.knowledges), "commit", "-q", "-m", "note"], capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("Task: T-XXXX", rejected.stderr)
        with_session = subprocess.run(["git", "-C", str(project.knowledges), "commit", "-q", "-m", f"note\n\nTask: none (a test)\n\n{CO_AUTHOR}\n{SESSION}"],
                                      capture_output=True, text=True)
        self.assertNotEqual(with_session.returncode, 0)
        self.assertIn(f"Leave this out of the commit message: {SESSION}", with_session.stderr)
        project.git("commit", "-q", "-m", "note\n\nTask: none (a test)", cwd=project.knowledges)

    def test_project_settings_must_not_hold_vedias_settings(self):
        project = self.project
        project.write("knowledges/vedia.json", json.dumps({**CONFIG, "max_actions_per_task": 5}))
        self.assertIn("max_actions_per_task", project.vedia("check").stderr)


class HookTest(unittest.TestCase):
    def setUp(self):
        self.project = Project(self)

    def test_tools_are_refused_outside_a_task(self):
        project = self.project
        self.assertIn("No task is open", project.tool())
        project.start(request="make it")
        self.assertIsNone(project.tool())

    def test_the_knowledge_and_the_rules_can_be_read_outside_a_task(self):
        project = self.project
        for path in ("knowledges/vedia.json", "vedia/WORKFLOW.md", "CLAUDE.md", "vedia.json"):
            self.assertIsNone(project.tool("Read", file_path=str(project.root / path)), path)
        self.assertIn("No task is open", project.tool("Read", file_path=str(project.root / "README.md")))

    def test_vedia_commands_run_outside_a_task_but_not_inside_other_commands(self):
        project = self.project
        self.assertIsNone(project.tool(command="python3 vedia/vedia.py status"))
        self.assertIn("No task is open", project.tool(command="python3 vedia/vedia.py status && ls"))

    def test_a_task_has_a_limited_number_of_actions_and_a_subtask_has_its_own(self):
        project = self.project
        project.start(request="make it")
        for _ in range(3):
            self.assertIsNone(project.tool())
        self.assertIn("reached 3 actions", project.tool())
        project.start()
        self.assertIsNone(project.tool())

    def test_task_records_cannot_be_edited_directly(self):
        project = self.project
        project.start(request="make it")
        refused = project.tool("Edit", file_path=str(project.knowledges / "tasks/T-0001.md"))
        self.assertIn("not edited directly", refused)

    def test_getting_around_git_hooks_is_refused(self):
        project = self.project
        project.start(request="make it")
        bypasses = ["git commit --no" + "-verify -m x", "git -c core.hooks" + "Path=/dev/null commit -m x", "git commit -" + "n -m x"]
        for command in bypasses:
            self.assertIn("git hooks", project.tool(command=command), command)

    def test_a_turn_ends_with_an_open_task_only_after_a_wait_since_the_users_last_message(self):
        project = self.project
        project.prompt()
        project.start(request="make it")
        self.assertIn("T-0001 is still open", project.stop())
        time.sleep(1)
        project.vedia("wait", "--for", "whether it looks right")
        self.assertIsNone(project.stop())
        project.prompt("<task-notification> a subagent finished")
        self.assertIsNone(project.stop())
        time.sleep(1)
        project.prompt("looks wrong")
        self.assertIn("T-0001 is still open", project.stop())
        self.assertIsNone(project.stop([{"type": "subagent", "status": "running"}]))

    def test_a_turn_cannot_end_with_an_uncommitted_top_level_record(self):
        project = self.project
        project.start(request="make it")
        project.end()
        project.git("reset", "-q", "--soft", "HEAD~1", cwd=project.knowledges)
        self.assertIn("not committed", project.stop())

    def test_tool_calls_are_journaled_with_the_innermost_task(self):
        project = self.project
        project.start(request="make it")
        project.start()
        project.hook("journal", {"hook_event_name": "PostToolUse", "tool_name": "Bash",
                                 "tool_input": {"command": "ls"}, "tool_response": {"stdout": "x" * 5000}})
        record = json.loads(next((project.root / ".vedia/journal").glob("*.jsonl")).read_text())
        self.assertEqual(record["task"], "T-0001.1")
        self.assertIn("characters left out", record["result"]["stdout"])

    def test_a_session_starts_with_the_commands_and_the_open_tasks(self):
        project = self.project
        project.start(request="make it")
        shown = project.hook("session-start", {}).stdout
        self.assertIn("python3 vedia/vedia.py start", shown)
        self.assertIn("- T-0001 title", shown)

    def test_a_broken_vedia_lets_only_its_repair_through(self):
        project = self.project
        project.write("vedia/vedia.py", "this is not python\n")
        self.assertIn("vedia/vedia.py is broken", project.tool())
        self.assertIsNone(project.tool("Edit", file_path=str(project.root / "vedia/vedia.py")))



class ConversationTest(unittest.TestCase):
    def setUp(self):
        self.project = Project(self)

    @staticmethod
    def user(text, **fields):
        return {"type": "user", "message": {"content": text}, **fields}

    @staticmethod
    def assistant(*blocks):
        return {"type": "assistant", "message": {"model": "model-1", "content": list(blocks)}}

    def test_what_was_said_is_saved_once_in_the_original_wording_with_its_speaker(self):
        project = self.project
        project.transcribe(
            self.user("\u6d88\u3059\n  keep this", origin={"kind": "human"}),
            self.assistant({"type": "thinking", "thinking": ""}, {"type": "text", "text": "I will look"}),
            self.assistant({"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}),
            self.user([{"type": "tool_result", "content": "a file"}]),
            {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "stop that", "origin": {"kind": "human"}}},
            {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "it ended", "origin": {"kind": "task-notification"}}},
            self.user("Stop hook feedback", isMeta=True),
            self.user([{"type": "text", "text": "a summary"}], isCompactSummary=True),
            {"type": "system", "subtype": "compact_boundary", "account": "private"},
            self.assistant({"type": "text", "text": "x" * 10000}),
        )
        self.assertIsNone(project.stop())
        expected = [("user", "\u6d88\u3059\n  keep this"), ("assistant", "I will look"), ("user", "stop that"), ("claude-code", "it ended"),
                    ("claude-code", "Stop hook feedback"), ("claude-code", "a summary"), ("assistant", "x" * 10000)]
        self.assertEqual(project.said(), expected)
        record = next(record for record in project.journal() if record.get("text") == "I will look")
        self.assertEqual((record["session"], record["model"]), ("s1", "model-1"))
        self.assertIn(":05.678", record["time"])
        self.assertIsNone(project.stop())
        self.assertEqual(project.said(), expected)

    def test_a_line_still_being_written_waits_for_the_next_time(self):
        project = self.project
        project.transcribe(self.user("first"))
        project.transcribe(self.user("second"), end="")
        project.stop()
        self.assertEqual(project.said(), [("user", "first")])
        project.transcribe(end="\n")
        project.stop()
        self.assertEqual(project.said(), [("user", "first"), ("user", "second")])

    def test_a_session_that_was_cut_off_is_saved_when_the_next_one_starts(self):
        project = self.project
        project.transcribe(self.user("cut off"), session="s0")
        project.hook("session-start", {})
        self.assertEqual(project.said(), [("user", "cut off")])

    def test_a_session_start_records_the_version_of_the_rules(self):
        project = self.project
        project.write("vedia.json", json.dumps({**BASE_CONFIG, "max_actions_per_task": 4}))
        project.hook("session-start", {"source": "compact"})
        record = project.journal()[-1]
        self.assertEqual((record["session"], record["source"]), ("s1", "compact"))
        self.assertEqual(record["vedia"], project.git("rev-parse", "--short", "HEAD").stdout.strip() + "-dirty")


class ReproductionTest(unittest.TestCase):
    def setUp(self):
        self.project = Project(self)
        self.project.start(request="check it")

    def test_a_trial_needs_the_hypothesis_and_the_prediction_first(self):
        project = self.project
        project.vedia("new-rep", "sample")
        self.assertIn("Write the hypothesis and the prediction first", project.vedia("trial", "R-0001").stderr)

    def test_a_trial_runs_twice_and_records_what_it_saw(self):
        project = self.project
        directory = project.reproduction()
        self.assertEqual(project.vedia("trial", "R-0001").returncode, 0)
        evidence = project.evidence(directory)
        self.assertTrue(evidence["reproducible"])
        self.assertTrue(evidence["expectation_matched"])
        self.assertEqual(evidence["versions"], {"tool": "tool-1"})
        self.assertIn("run.sh", evidence["inputs"])

    def test_output_that_differs_between_runs_is_not_reproduced(self):
        project = self.project
        directory = project.reproduction(script="echo $RANDOM$RANDOM$RANDOM")
        self.assertNotEqual(project.vedia("trial", "R-0001").returncode, 0)
        self.assertFalse(project.evidence(directory)["reproducible"])

    def test_a_trial_reports_a_guarded_path_it_changed(self):
        project = self.project
        guarded = project.root / "guarded"
        guarded.mkdir()
        project.write("knowledges/vedia.json", json.dumps({**CONFIG, "trial": {"env": {}, "guard_paths": [str(guarded)]}}))
        directory = project.reproduction(script=f"touch {guarded}/new; echo ok")
        project.vedia("trial", "R-0001")
        self.assertFalse(project.evidence(directory)["guard_unchanged"])

    def test_the_record_of_a_trial_cannot_be_edited_directly(self):
        project = self.project
        directory = project.reproduction()
        self.assertIn("not edited directly", project.tool("Write", file_path=str(directory / "evidence.json")))



class CommitTest(unittest.TestCase):
    def setUp(self):
        self.project = Project(self)
        self.repo = self.project.product()

    def change(self, text="print('name')\n"):
        (self.repo / "app.py").write_text(text)

    def test_a_commit_needs_an_open_task_and_a_checked_diff(self):
        project = self.project
        self.change()
        self.assertIn("No task is open", project.commit_change("product", ["app.py"], review=False).stderr)
        project.start(request="build it")
        self.assertIn("was not checked", project.commit_change("product", ["app.py"], review=False).stderr)
        self.assertEqual(project.commit_change("product", ["app.py"]).returncode, 0)

    def test_what_is_committed_is_english_and_free_of_record_ids(self):
        project = self.project
        project.start(request="build it")
        self.change("print('\u540d\u524d')\n")
        self.assertIn("app.py:1", project.commit_change("product", ["app.py"]).stderr)
        self.change()
        for subject in ("fix(app): \u540d\u524d", "fix(app): print the name for T-0001"):
            self.assertIn("breaks the rules", project.commit_change("product", ["app.py"], subject).stderr, subject)

    def test_a_commit_message_has_one_form(self):
        project = self.project
        project.start(request="build it")
        self.change()
        subject, body = "fix(app): print the name", "The name was missing. It is now in its\nplace: the first line."
        refused = {
            "Make the subject": [
                f"{first}\n\n{body}\n\n{CO_AUTHOR}"
                for first in ("print the name", "fix(app): Print the name", "fix(app): print the name.", f"{subject}\nand more")
            ],
            "Say in a body": [subject, f"{subject}\n{body}", f"{subject}\n\n{CO_AUTHOR}"],
            "End with a paragraph of one line": [
                f"{subject}\n\n{body}",
                f"{subject}\n\n{body}\n{CO_AUTHOR}",
                f"{subject}\n\n{body}\n\n{CO_AUTHOR}\n{CO_AUTHOR}",
                f"{subject}\n\n{body}\n\n{CO_AUTHOR}\n\n{CO_AUTHOR}",
                f"{subject}\n\n{body}\n\nCo-Authored-By: Someone <someone@example.com>",
            ],
            "Leave this out: Claude-Session: https": [
                f"{subject}\n\n{body}\n\n{CO_AUTHOR}\n{SESSION}",
                f"{subject}\n\n{body}\n\n{SESSION}\n{CO_AUTHOR}",
                f"{subject}\n\n{body}\n\n{SESSION}\n\n{CO_AUTHOR}",
                f"{subject}\n\n{body}\n\n{CO_AUTHOR}\n\n{SESSION}",
            ],
            "Leave this out: https://claude.ai/": [
                f"{subject}\n\n{body} See https://claude.ai/code/session_0123\n\n{CO_AUTHOR}",
                f"{subject}\n\n{body}\n# {SESSION}\n\n{CO_AUTHOR}",
            ],
        }
        for reason, messages in refused.items():
            for message in messages:
                with self.subTest(reason=reason, message=message):
                    result = project.commit_change("product", ["app.py"], message=message)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(reason, result.stderr)
        other_model = CO_AUTHOR.replace("Opus 5.5", "Haiku 5.5")
        self.assertEqual(project.commit_change("product", ["app.py"], message=f"{subject}\n\n{body}\n\n{other_model}").returncode, 0)

    def test_only_a_task_without_subtasks_commits(self):
        project = self.project
        project.start(request="build it")
        project.start()
        project.end()
        self.change()
        self.assertIn("has subtasks, so it cannot commit", project.commit_change("product", ["app.py"]).stderr)
        project.start()
        self.assertEqual(project.commit_change("product", ["app.py"]).returncode, 0)

    def test_a_task_commits_once_but_may_amend_its_own_commit(self):
        project = self.project
        project.start(request="build it")
        self.change()
        project.commit_change("product", ["app.py"])
        first = project.git("rev-parse", "HEAD", cwd=self.repo).stdout.strip()
        self.change("print('name!')\n")
        self.assertIn("this second commit was undone", project.commit_change("product", ["app.py"]).stderr)
        self.assertEqual(project.git("rev-parse", "HEAD", cwd=self.repo).stdout.strip(), first)
        self.assertIn("app.py", project.git("diff", "--cached", "--name-only", cwd=self.repo).stdout)
        self.assertEqual(project.commit_change("product", ["app.py"], amend=True).returncode, 0)
        (project.root / "vedia/NOTES.md").write_text("notes\n")
        self.assertIn("commits once", project.commit_change(".", ["vedia/NOTES.md"], "docs(notes): add notes").stderr)
        project.git("rm", "-q", "--cached", "vedia/NOTES.md")
        (project.root / "vedia/NOTES.md").unlink()
        amended = project.git("rev-parse", "HEAD", cwd=self.repo).stdout.strip()
        project.end()
        self.assertIn(f"- commit: product@{amended}", project.record())

    def test_a_task_that_committed_cannot_start_subtasks(self):
        project = self.project
        project.start(request="build it")
        self.change()
        project.commit_change("product", ["app.py"])
        self.assertIn("split before it commits", project.start().stderr)

    def test_each_task_records_its_own_commit(self):
        project = self.project
        project.start(request="build it")
        for text in ("print('a')\n", "print('b')\n"):
            project.start()
            self.change(text)
            project.commit_change("product", ["app.py"])
            head = project.git("rev-parse", "HEAD", cwd=self.repo).stdout.strip()
            project.end()
            self.assertIn(f"- commit: product@{head}", project.record())
        self.assertEqual(project.end().returncode, 0)

    def test_a_top_level_task_ends_with_uncommitted_changes_only_when_the_user_says_so(self):
        project = self.project
        project.start(request="build it")
        self.change()
        ended = project.end()
        self.assertIn("product/app.py", ended.stderr)
        no_commit = project.vedia("end", "--result", "r", "--comparison", "match", "--update", "none (n)", "--evidence", "none",
                                  "--no-commit", "the user will commit it")
        self.assertEqual(no_commit.returncode, 0)
        self.assertIn("- why not committed: the user will commit it", project.record())

    def test_vedia_itself_is_committed_the_same_way(self):
        project = self.project
        project.start(request="fix vedia")
        project.write("vedia/NOTES.md", "notes\n")
        self.assertIn("was not checked", project.commit_change(".", ["vedia/NOTES.md"], "docs(notes): add notes", review=False).stderr)
        self.assertEqual(project.commit_change(".", ["vedia/NOTES.md"], "docs(notes): add notes").returncode, 0)
        project.end()
        self.assertIn("- commit: vedia@", project.record())

    def test_a_product_holds_no_files_about_the_ai_and_keeps_its_hooks_on(self):
        project = self.project
        (self.repo / "CLAUDE.md").write_text("rules\n")
        self.assertIn("holds CLAUDE.md", project.vedia("check").stderr)
        (self.repo / "CLAUDE.md").unlink()
        project.git("config", "--unset", "core.hooks" + "Path", cwd=self.repo)
        self.assertIn("the git hooks of the product product are off", project.vedia("check").stderr)

    def test_vedia_itself_can_be_developed_as_a_product(self):
        project = self.project
        (self.repo / "CLAUDE.md").write_text("rules\n")
        (self.repo / "vedia").mkdir()
        (self.repo / "vedia/vedia.py").write_text("print('vedia')\n")
        self.assertEqual(project.vedia("check").stderr, "")
        project.start(request="improve vedia")
        self.assertEqual(project.commit_change("product", ["CLAUDE.md", "vedia"], "feat(vedia): start").returncode, 0)


class SubagentTest(unittest.TestCase):
    def setUp(self):
        self.project = Project(self)
        self.repo = self.project.product()
        self.project.start(request="build it")

    def agent(self, agent_id="a1", agent_type="general-purpose"):
        result = self.project.hook("subagent-start", {"agent_id": agent_id, "agent_type": agent_type})
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_a_subagent_is_told_what_it_may_not_do_and_how_to_report(self):
        brief = self.agent()
        self.assertIn("outside the product directories (product)", brief)
        self.assertIn("separate what you observed yourself", brief)

    def test_a_subagent_works_only_while_the_task_that_started_it_is_open(self):
        project = self.project
        project.start()
        self.agent()
        self.assertIsNone(project.tool(agent_id="a1"))
        project.end()
        self.assertIn("has ended", project.tool(agent_id="a1"))
        self.assertIn("no record of this subagent", project.tool(agent_id="a2"))

    def test_a_subagent_writes_no_records_commits_nothing_and_writes_only_in_products(self):
        project = self.project
        self.agent()
        self.assertIn("only status and check", project.tool(agent_id="a1", command="python3 vedia/vedia.py end --result r"))
        self.assertIsNone(project.tool(agent_id="a1", command="python3 vedia/vedia.py status"))
        self.assertIn("cannot change git's index", project.tool(agent_id="a1", command="git -C product commit -m x"))
        self.assertIsNone(project.tool(agent_id="a1", command="git -C product log"))
        self.assertIn("writes only inside the product", project.tool("Write", agent_id="a1", file_path=str(project.root / "vedia/x.py")))
        self.assertIsNone(project.tool("Write", agent_id="a1", file_path=str(self.repo / "app.py")))

    def test_a_subagents_work_is_not_counted_and_is_journaled_with_the_task_that_started_it(self):
        project = self.project
        self.agent()
        project.start()
        for _ in range(5):
            self.assertIsNone(project.tool(agent_id="a1"))
        self.assertIsNone(project.tool())
        project.observe("Bash", agent_id="a1", command="ls")
        record = json.loads(next((project.root / ".vedia/journal").glob("*.jsonl")).read_text().splitlines()[-1])
        self.assertEqual(record["task"], "T-0001")

    def test_the_end_of_a_task_names_the_subagents_it_used(self):
        project = self.project
        project.start()
        self.agent("a1", "Explore")
        self.agent("a2", "Explore")
        project.end()
        self.assertIn("- subagents: Explore x2", project.record())


class RuleTest(unittest.TestCase):
    def test_changing_the_rules_stops_once_per_request_to_ask_the_user_first(self):
        project = Project(self)
        project.start(request="change the rules")
        rule = str(project.root / "vedia/WORKFLOW.md")
        self.assertIn("tell the user what will change and why", project.tool("Edit", file_path=rule))
        self.assertIsNone(project.tool("Edit", file_path=rule))
        project.start()
        self.assertIsNone(project.tool("Write", file_path=str(project.root / "README.md")))
        project.end()
        project.end()
        project.start(request="change them again")
        self.assertIn("tell the user", project.tool("Write", file_path=str(project.root / "CLAUDE.md")))

    def test_the_rules_of_vedia_developed_as_a_product_are_asked_about_too(self):
        project = Project(self)
        repo = project.product()
        project.start(request="improve vedia")
        self.assertIsNone(project.tool("Edit", file_path=str(repo / "README.md")))
        (repo / "vedia").mkdir()
        (repo / "vedia/vedia.py").write_text("print('vedia')\n")
        self.assertIn("tell the user", project.tool("Edit", file_path=str(repo / "vedia/WORKFLOW.md")))


class SharedKnowledgeTest(unittest.TestCase):
    def setUp(self):
        self.project = Project(self)

    def errors(self):
        return self.project.vedia("check").stderr

    def test_shared_knowledge_is_written_only_after_a_declaration_in_an_open_task(self):
        project = self.project
        target = str(project.root / "shared/world-model/claude-code.md")
        project.start(request="look into Claude Code")
        refused = project.tool("Write", file_path=target)
        self.assertIn("Claude Code itself", refused)
        self.assertIn("merely related", refused)
        self.assertIn("--subject is one of", project.share(subject="how Python behaves").stderr)
        project.start()
        self.assertEqual(project.share().returncode, 0)
        self.assertIn("- subject: Claude Code itself", project.record())
        self.assertIsNone(project.tool("Write", file_path=target))
        project.end()
        # A declaration holds only while its task is open
        self.assertIn("declare what it is knowledge about", project.tool("Write", file_path=target))

    def test_shared_knowledge_written_without_a_declaration_cannot_be_committed(self):
        project = self.project
        project.start(request="look into Claude Code")
        project.start()
        project.shared_claims("- W-001 (hypothesis): hooks also run for subagents\n  - evidence: task:project/T-0001.1\n  - scope: unchecked\n")
        refused = project.commit_change(".", ["shared"], "docs(shared): say hooks run for subagents")
        self.assertIn("changed without a declaration", refused.stderr)
        project.share()
        self.assertEqual(project.commit_change(".", ["shared"], "docs(shared): say hooks run for subagents").returncode, 0)
        self.assertEqual(project.end(update="shared:W-001").returncode, 0)
        self.assertEqual(project.end().returncode, 0)

    def test_shared_claims_are_referred_to_with_a_prefix(self):
        project = self.project
        project.claims("- W-001 (hypothesis): the project's claim\n  - evidence: none (a guess)\n  - scope: unchecked\n")
        project.shared_claims("- W-001 (hypothesis): the shared claim\n  - evidence: none (a guess)\n  - scope: Claude Code 2.1\n")
        self.assertEqual(self.errors(), "")
        shown = project.hook("session-start", {}).stdout
        self.assertIn("- world-model/part.md: 1 claim", shown)
        self.assertIn("- shared/world-model/claude-code.md: 1 claim", shown)
        started = project.start(request="look into it", premise="shared:W-001")
        self.assertIn("shared:W-001 (hypothesis): the shared claim / scope: Claude Code 2.1", started.stdout)
        self.assertIn("not in the world model", project.start(premise="shared:W-002").stderr)

    def test_shared_claims_name_the_project_of_their_tasks(self):
        project = self.project
        project.shared_claims("- W-001 (hypothesis): a shared claim\n  - evidence: task:T-0001\n  - scope: unchecked\n")
        self.assertIn("names the project of its task", self.errors())
        # Another project's task cannot be looked up from this clone, so only its form is checked
        project.shared_claims("- W-001 (hypothesis): a shared claim\n  - evidence: task:other/T-0009.2\n  - scope: unchecked\n")
        self.assertEqual(self.errors(), "")
        project.shared_claims("- W-001 (hypothesis): a shared claim\n  - evidence: task:project/T-0009\n  - scope: unchecked\n")
        self.assertIn("there is no task project/T-0009", self.errors())
        project.shared_claims("- W-001 (hypothesis): a shared claim\n  - evidence: none (a guess)\n  - scope: unchecked\n")
        project.commit()
        project.start(request="check it")
        project.share()
        project.shared_claims("- W-001 (hypothesis): a checked shared claim\n  - evidence: task:T-0001\n  - scope: unchecked\n")
        self.assertIn("Add task:project/T-0001", project.end(update="shared:W-001").stderr)
        project.shared_claims("- W-001 (hypothesis): a checked shared claim\n  - evidence: task:project/T-0001\n  - scope: unchecked\n")
        self.assertIn("shared:W-001 of the world model changed since HEAD", project.end().stderr)

    def test_shared_knowledge_holds_only_its_own_kinds_of_files(self):
        project = self.project
        project.write("shared/notes.md", "notes\n")
        project.write("shared/world-model/sub/x.md", "x\n")
        errors = self.errors()
        self.assertIn("shared/notes.md: shared/ holds only", errors)
        self.assertIn("shared/world-model/sub/x.md: shared/ holds only", errors)

    def test_shared_reproductions_are_checked_against_the_shared_settings(self):
        project = self.project
        project.start(request="check it")
        created = project.vedia("new-rep", "--shared", "sample").stdout
        self.assertIn("shared/reproductions/R-0001-sample", created)
        self.assertIn("trial shared:R-0001", created)
        directory = project.root / "shared/reproductions/R-0001-sample"
        (directory / "hypothesis.md").write_text("- hypothesis: ok is printed\n- fails if: ok is not printed\n")
        (directory / "expected.txt").write_text("ok\n")
        (directory / "run.sh").write_text("echo ok\n")
        self.assertEqual(project.vedia("trial", "shared:R-0001").returncode, 0)
        project.shared_claims("- W-001 (confirmed): ok is printed\n  - evidence: rep:R-0001\n  - scope: tool-1\n")
        self.assertEqual(self.errors(), "")
        # A shared reproduction is checked against the versions in shared/vedia.json, not the project's
        project.config({**CONFIG, "versions": {"tool": "echo tool-2"}})
        self.assertEqual(self.errors(), "")
        project.write("shared/vedia.json", json.dumps({**SHARED_CONFIG, "versions": {"tool": "echo tool-2"}}))
        self.assertIn("shared:R-0001 ran with", self.errors())


class WorldModelTest(unittest.TestCase):
    def setUp(self):
        self.project = Project(self)

    def errors(self):
        return self.project.vedia("check").stderr

    def test_a_world_model_document_has_a_fixed_structure(self):
        self.project.write("knowledges/world-model/part.md", "# Part\n## Specification\n- W-1 a claim\n")
        errors = self.errors()
        self.assertIn("the headings must be Role and design, Specification", errors)
        self.assertIn("not in the form of a claim", errors)

    def test_prose_that_mentions_a_claim_is_not_a_claim(self):
        self.project.claims("- W-001 (hypothesis): it works\n  - evidence: none (a guess)\n  - scope: unchecked\n"
                            "- It failed under the conditions of W-001\n")
        self.assertEqual(self.errors(), "")

    def test_a_confirmed_claim_needs_strong_evidence(self):
        self.project.claims("- W-001 (confirmed): it works\n  - evidence: ref:https://example.com/blog\n  - scope: tool-1\n")
        self.assertIn("needs valid rep, src or spec evidence", self.errors())
        self.project.claims("- W-001 (confirmed): it works\n  - evidence: spec:https://example.com/spec\n  - scope: tool-1\n")
        self.assertEqual(self.errors(), "")

    def test_reproduction_evidence_holds_only_while_it_reproduces_from_the_same_files(self):
        project = self.project
        project.start(request="check it")
        directory = project.reproduction()
        project.vedia("trial", "R-0001")
        project.claims("- W-001 (confirmed): ok is printed\n  - evidence: rep:R-0001\n  - scope: tool-1\n")
        self.assertEqual(self.errors(), "")
        (directory / "run.sh").write_text("echo ok; echo more\n")
        self.assertIn("changed after it ran", self.errors())
        (directory / "run.sh").write_text("echo $RANDOM$RANDOM$RANDOM\n")
        project.vedia("trial", "R-0001")
        self.assertIn("did not reproduce", self.errors())

    def test_commands_in_the_settings_run_at_the_root_wherever_vedia_is_called_from(self):
        project = self.project
        project.write("version.txt", "tool-1\n")
        project.config({**CONFIG, "versions": {"tool": "cat version.txt"}})
        project.reproduction()
        project.vedia("trial", "R-0001")
        project.claims("- W-001 (confirmed): ok is printed\n  - evidence: rep:R-0001\n  - scope: tool-1\n")
        self.assertEqual(self.errors(), "")
        # The git hook of knowledges/ runs vedia from inside knowledges/
        project.git("add", "-A", cwd=project.knowledges)
        project.git("commit", "-q", "-m", "note\n\nTask: none (a test)", cwd=project.knowledges)

    def test_source_evidence_holds_until_the_cited_file_changes(self):
        project = self.project
        source = project.source({"v1": {"a.c": "int load_module(void);\n"}, "v2": {"b.c": "x\n"}, "v3": {"a.c": "int other(void);\n"}})

        def current(revision):
            project.config({**CONFIG, "sources": {"lib": {"repo": str(source), "current": f"echo {revision}"}}})

        current("v1")
        project.claims("- W-001 (confirmed): load_module loads it\n  - evidence: src:lib@v1:a.c#load_module\n  - scope: lib v1\n")
        self.assertEqual(self.errors(), "")
        current("v2")
        self.assertEqual(self.errors(), "")
        current("v3")
        self.assertIn("changed by the current revision v3", self.errors())
        current("v1")
        project.claims("- W-001 (confirmed): it loads\n  - evidence: src:lib@v1:a.c#missing, src:lib@v1:none.c\n  - scope: lib v1\n")
        errors = self.errors()
        self.assertIn("the symbol missing of src:lib@v1:a.c#missing is not in the file", errors)
        self.assertIn("is not in revision v1", errors)

    def test_a_premise_must_exist_and_its_evidence_must_still_hold(self):
        project = self.project
        self.assertIn("not in the world model", project.start(request="build it", premise="W-009").stderr)
        project.start(request="check it")
        project.reproduction()
        project.vedia("trial", "R-0001")
        project.observe("Bash", command="python3 vedia/vedia.py trial R-0001")
        project.claims("- W-001 (confirmed): ok is printed\n  - evidence: rep:R-0001, task:T-0001\n  - scope: tool-1\n")
        self.assertEqual(project.end(update="W-001").returncode, 0)
        started = project.start(request="use it", premise="W-001")
        self.assertIn("scope: tool-1", started.stdout)
        project.end()
        project.config({**CONFIG, "versions": {"tool": "echo tool-2"}})
        self.assertIn("evidence no longer holds", project.start(request="use it again", premise="W-001").stderr)

    def test_an_updated_claim_cites_the_task_that_updated_it(self):
        project = self.project
        project.claims("- W-001 (hypothesis): it works\n  - evidence: none (a guess)\n  - scope: unchecked\n")
        project.commit()
        project.start(request="check it")
        project.claims("- W-001 (hypothesis): it works fast\n  - evidence: none (a guess)\n  - scope: unchecked\n")
        self.assertIn("Add task:T-0001 to the evidence of W-001", project.end(update="W-001").stderr)

    def test_every_change_to_the_world_model_must_be_declared(self):
        project = self.project
        project.claims("- W-001 (hypothesis): it works\n  - evidence: none (a guess)\n  - scope: unchecked\n")
        project.commit()
        project.start(request="build it")
        project.start()
        # Even when someone else rewrote it, the task cannot end until the change is owned
        project.claims("- W-001 (hypothesis): it works fast\n  - evidence: task:T-0001.1\n  - scope: unchecked\n")
        self.assertIn("W-001 of the world model changed since HEAD", project.end().stderr)
        self.assertEqual(project.end(update="W-001").returncode, 0)
        # A change declared by a subtask counts as declared when the parent ends
        self.assertEqual(project.end().returncode, 0)
        project.start(request="tidy it")
        project.claims("")
        self.assertIn("W-001 of the world model was removed", project.end().stderr)

    def test_unchanged_claims_in_a_file_with_a_non_ascii_name_need_no_declaration(self):
        project = self.project
        project.claims("- W-001 (hypothesis): it works\n  - evidence: none (a guess)\n  - scope: unchecked\n", name="\u90e8\u54c1.md")
        project.commit()
        project.start(request="use it")
        self.assertEqual(project.end().returncode, 0)

    def test_confirming_a_claim_needs_the_ais_own_observation_of_its_evidence(self):
        project = self.project
        source = project.source({"v1": {"load.c": "int load_module(void);\n"}})
        project.config({**CONFIG, "sources": {"lib": {"repo": str(source), "current": "echo v1"}}})
        project.claims("- W-001 (confirmed): load_module loads it\n  - evidence: src:lib@v1:load.c#load_module, task:T-0001\n  - scope: lib\n")
        project.start(request="check it")
        # What a subagent read, or what an instruction only names, is not the AI's own observation
        project.observe("Read", agent_id="a1", file_path=str(source / "load.c"))
        project.observe("Agent", prompt="read load_module in source/load.c and report")
        self.assertIn("observe at least one", project.end(update="W-001").stderr)
        project.observe("Bash", command="git -C source show v1:load.c")
        self.assertEqual(project.end(update="W-001").returncode, 0)

    def test_a_session_lists_the_world_model_within_what_a_hook_can_deliver(self):
        project = self.project
        claims = "".join(f"- W-{n:03d} (hypothesis): claim {n} about the part, long enough to add up across many claims\n"
                         "  - evidence: none (a guess)\n  - scope: part 1.0\n" for n in range(1, 301))
        project.claims(claims)
        shown = project.hook("session-start", {}).stdout
        self.assertIn("- world-model/part.md: 300 claims", shown)
        self.assertNotIn("claim 1 about the part", shown)
        # Claude Code keeps only 10,000 characters of a hook's output in the context
        self.assertLess(len(shown), 10000)


class DecisionTest(unittest.TestCase):
    def setUp(self):
        self.project = Project(self)
        self.recent = self.project.knowledges / "recent.md"

    def decide(self, text):
        self.project.write("knowledges/decisions.md", "# Decisions\n\n" + text)
        # Any tool call refreshes the recent decisions
        self.project.observe("Bash", command="ls")
        return self.recent.read_text()

    def test_init_lays_out_the_instructions_the_understanding_and_the_decisions(self):
        knowledges = self.project.knowledges
        self.assertIn("told in every session", (knowledges / "instructions.md").read_text())
        self.assertIn("Changed only with the user's agreement", (knowledges / "understanding.md").read_text())
        self.assertIn("replaces the old one", (knowledges / "decisions.md").read_text())
        self.assertIn("# Recent decisions", self.recent.read_text())

    def test_claude_md_loads_the_instructions_the_understanding_and_the_recent_decisions_but_not_all_decisions(self):
        imports = (VEDIA_DIR.parent / "CLAUDE.md").read_text()
        self.assertIn("@knowledges/instructions.md", imports)
        self.assertIn("@knowledges/understanding.md", imports)
        self.assertIn("@knowledges/recent.md", imports)
        self.assertNotIn("@knowledges/decisions.md", imports)

    def test_decisions_of_the_open_task_are_recent_until_it_ends(self):
        project = self.project
        project.write("knowledges/decisions.md", "# Decisions\n\n- Keys follow tmux\n  - refuted if: a key differs from tmux\n- No mouse\n")
        project.commit()
        project.start(request="decide more")
        recent = self.decide("- Keys follow tmux and screen\n  - refuted if: a key differs from both\n- No mouse\n- Dark theme only\n")
        decided = recent.split("## Decided or changed")[1].split("## Replaced or withdrawn")[0]
        self.assertIn("- Keys follow tmux and screen\n  - refuted if: a key differs from both", decided)
        self.assertIn("- Dark theme only", decided)
        self.assertNotIn("No mouse", recent)
        self.assertIn("- Keys follow tmux\n  - refuted if: a key differs from tmux", recent.split("## Replaced or withdrawn")[1])
        time.sleep(1)
        project.vedia("wait", "--for", "whether to change understanding.md", "--understanding", "it stays as it is")
        time.sleep(1)
        project.prompt("fine")
        self.assertEqual(project.end().returncode, 0)
        self.assertNotIn("Dark theme only", self.recent.read_text())
        self.assertEqual(project.git("status", "--porcelain", cwd=project.knowledges).stdout, "")



class UnderstandingTest(unittest.TestCase):
    def setUp(self):
        self.project = Project(self)
        self.project.start(request="discuss the design")

    def propose(self, text="add that keys follow tmux"):
        time.sleep(1)
        return self.project.vedia("wait", "--for", "whether to change understanding.md", "--understanding", text)

    def answer(self):
        time.sleep(1)
        self.project.prompt("yes, do it")

    def decide(self, text="- Keys follow tmux\n"):
        self.project.write("knowledges/decisions.md", "# Decisions\n\n" + text)

    def test_a_task_that_changed_no_decision_is_not_asked(self):
        self.assertEqual(self.project.end().returncode, 0)

    def test_a_task_that_changed_the_decisions_ends_only_after_the_user_answers_a_proposal(self):
        project = self.project
        self.decide()
        self.assertIn("decisions.md changed in this task", project.end().stderr)
        self.propose()
        self.assertIn("decisions.md changed", project.end().stderr)
        self.answer()
        self.assertEqual(project.end().returncode, 0)
        self.assertIn("- understanding: add that keys follow tmux", project.record())

    def test_a_decision_changed_after_the_proposal_needs_a_new_one(self):
        project = self.project
        self.decide()
        self.propose()
        self.answer()
        time.sleep(1)
        self.decide("- Keys follow tmux and screen\n")
        self.assertIn("decisions.md changed", project.end().stderr)
        self.propose("add that keys follow tmux and screen")
        self.answer()
        self.assertEqual(project.end().returncode, 0)

    def test_the_understanding_is_written_only_after_the_user_answers_a_proposal(self):
        project = self.project
        target = str(project.knowledges / "understanding.md")
        self.assertIn("only with the user's agreement", project.tool("Write", file_path=target))
        self.propose()
        self.assertIn("only with the user's agreement", project.tool("Write", file_path=target))
        self.answer()
        self.assertIsNone(project.tool("Write", file_path=target))

    def test_the_understanding_written_after_the_answer_lets_the_task_end(self):
        project = self.project
        self.decide()
        self.propose()
        self.answer()
        time.sleep(1)
        project.write("knowledges/understanding.md", "# Understanding\n\n- Keys follow tmux\n")
        self.assertEqual(project.end().returncode, 0)

    def test_an_understanding_changed_without_asking_stops_the_end(self):
        project = self.project
        project.write("knowledges/understanding.md", "# Understanding\n\n- The terminal is for keyboard users\n")
        self.assertIn("understanding.md changed in this task", project.end().stderr)


if __name__ == "__main__":
    unittest.main()
