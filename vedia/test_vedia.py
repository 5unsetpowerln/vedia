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
BASE_CONFIG = {"max_actions_per_task": 3, "commit_trailers": []}
CONFIG = {"name": "project", "product_dirs": [], "versions": {"tool": "echo tool-1"},
          "trial": {"env": {}, "guard_paths": []}, "recommendations": []}


class Project:
    """A clone of vedia with its knowledges/, in a temporary directory."""

    def __init__(self, case):
        self.root = Path(tempfile.mkdtemp(prefix="vedia-test-"))
        self.knowledges = self.root / "knowledges"
        case.addCleanup(shutil.rmtree, self.root)
        shutil.copytree(VEDIA_DIR, self.root / "vedia", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(VEDIA_DIR.parent / ".gitignore", self.root / ".gitignore")
        self.write("vedia.json", json.dumps(BASE_CONFIG))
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

    def reproduction(self, script="echo ok", expected="ok"):
        directory = self.root / self.vedia("new-rep", "sample").stdout.split()[0]
        (directory / "hypothesis.md").write_text("- hypothesis: ok is printed\n- fails if: ok is not printed\n")
        (directory / "expected.txt").write_text(expected + "\n")
        (directory / "run.sh").write_text(script + "\n")
        return directory

    def evidence(self, directory):
        return json.loads((directory / "evidence.json").read_text())

    def hook(self, event, payload):
        return subprocess.run([sys.executable, str(self.root / "vedia/hook.py"), event],
                              input=json.dumps(payload), capture_output=True, text=True)

    def tool(self, name="Bash", **tool_input):
        """Run the PreToolUse hook. Returns the reason when it refuses, or None."""
        result = self.hook("pre-tool", {"tool_name": name, "tool_input": tool_input or {"command": "ls"}})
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

    def test_a_mismatch_needs_an_update_or_a_lesson_written_during_the_task(self):
        project = self.project
        project.start(request="make it")
        self.assertIn("Update the world model", project.end(comparison="mismatch").stderr)
        mistake = "none (mistake: ran the wrong command)"
        self.assertIn("tasks/lessons.md", project.end(comparison="mismatch", update=mistake).stderr)
        time.sleep(1)
        project.write("tasks/lessons.md", "# Lessons\n\n## Run the command the hypothesis names\n")
        self.assertEqual(project.end(comparison="mismatch", update=mistake).returncode, 0)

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
        for path in ("knowledges/vedia.json", "vedia/WORKFLOW.md", "CLAUDE.md", "tasks/lessons.md", "vedia.json"):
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


if __name__ == "__main__":
    unittest.main()
