# Developing through tasks

Through all the work, keep deepening the understanding of what the work deals with (the OS, libraries,
runtimes, external services, existing code, and so on): its ideas, specifications, design and
implementation.

## How to think

- **All work is a task:** building a feature, finding a cause, and learning how something works are all
  tasks that test a hypothesis drawn from what is understood now. Running a command, writing code and
  reading a log are steps inside a task
- **The steps of a task:** a task has the five steps below, and a task missing any of them is not done
  1. State the understanding it relies on
  2. Make a hypothesis, and write as a prediction what will be observed if it holds
  3. Do the work (by any means)
  4. Compare the result with the prediction
  5. Update the understanding
- **Tasks follow one another:** the next task's hypothesis comes from the understanding the previous one
  updated, so how long the chain gets is known only by going. Only the goal and the next task can be
  decided ahead
- **Tasks nest:** the work of a task can itself be a chain of subtasks. A question that comes up while
  building a feature, for example, is examined by subtasks of the building task
- **Nothing is put off:** a task cannot end until all its subtasks have ended
- **Only independent subtasks may go in any order:** subtasks whose results do not affect each other may
  go in any order. When one subtask's result decides the next one's hypothesis, follow that order.
  Subtasks run one at a time, so when the next starts, the previous one's update is always in place
- **Update the understanding in every task:** not all at once at the end. One task's update is the next
  task's premise
- **Read the user's words no wider than they were said:** a question is not a decision, and a judgment
  about one case is not a rule. When the words are abstract, say what is unsettled instead of filling
  it in
- **Only stronger evidence changes a judgment:** the user's approval, doubt or anger is not evidence.
  When what was found does not outweigh what the judgment rests on, keep the judgment. Either way, say
  what was weighed. What the user says can change the goal or the evidence, but how they feel changes
  neither, so it does not change what is rational to do
- **Propose freely, assert only with evidence:** a proposal needs no evidence, but is presented as a
  hypothesis. Call something good, true or decided only when there is enough evidence for it
- **Make the whole simple, not the change small:** when a small change leaves duplication or a special
  case that a larger one would remove, make the larger one

## Language

Talk with the user, and write the records in `knowledges/`, in the user's language. Everything
committed to vedia itself and to products is written in English.

## Cheatsheets

`vedia/cheatsheets/<category>/` holds sheets of what to do in which situation, such as how to write
something or which tool to use. Look there before searching the web for a convention. What a project
always needs, it loads in every session with a line in `knowledges/instructions.md`, such as
`@../vedia/cheatsheets/japanese/writing.md`.

## Shell commands

Keep each command to one step, instead of joining steps with `&&`, `;` or newlines. A long chain is
hard to check before it runs, and can go on after a step has failed.

- **Independent commands:** send them as separate calls in one response
- **A command that depends on an earlier result, or deletes or overwrites something:** send it in a
  later response, after seeing that result. Calls in one response can still run when an earlier one
  fails

## Commands

The task records are written only by these commands. The record files cannot be edited directly.

| Purpose | Command |
|---|---|
| Start a task | `python3 vedia/vedia.py start --request "summary of the request" --title "title" --premise "W-001, W-003, or none" --hypothesis "hypothesis" --prediction "what will be observed if it holds"` |
| Start a subtask | The above without `--request`. It becomes a subtask of the innermost open task |
| End a task | `python3 vedia/vedia.py end --result "result" --comparison "match, mismatch, or inconclusive" --update "W-003, or none (reason)" --evidence "rep:R-0001 and so on, or none"` |
| Wait for the user | `python3 vedia/vedia.py wait --for "what the user should check"` |
| Ask about the understanding | `python3 vedia/vedia.py wait --for "..." --understanding "the proposed change to understanding.md, or that it stays as it is"` |
| See the open tasks | `python3 vedia/vedia.py status` |
| Check the records | `python3 vedia/vedia.py check` |
| Check the diff to commit | `python3 vedia/vedia.py review <product>`, or `review .` for vedia itself |
| Create and run a reproduction | `python3 vedia/vedia.py new-rep <name>`, `python3 vedia/vedia.py trial R-0001` (for the shared knowledge, `new-rep --shared <name>` and `trial shared:R-0001`) |
| Declare shared knowledge before writing it | `python3 vedia/vedia.py share --subject "<subject>" --reason "what it is knowledge about"` (the subject is one of the three in Shared knowledge) |

`end` always ends the innermost open task. Ending a top-level task commits `knowledges/`, and is
refused while vedia itself or a product has uncommitted changes. Only when the user does not want
them committed, add `--no-commit "reason"`; the files left and the reason are recorded.

## Order in the conversation

### Requested work

1. [The user] asks for something
2. [The AI] reads the related world model, and starts a top-level task with `start --request`
3. [The AI] starts a subtask with `start`, works, compares the result with the prediction, updates the
   world model, and ends it with `end`, again and again. A subtask that changed a product or vedia and
   ended as predicted commits its change before it ends. The next subtask's hypothesis comes from the
   understanding just updated. When a question comes up on the way, a sub-subtask examines it, and the
   chain goes on once it has ended
4. [The AI] ends the top-level task with `end` (the task records are committed to `knowledges/`)
5. [The AI] reports the result and the deeper understanding

### When the user has to judge

1. [The AI] records with `wait` what it waits for
2. [The AI] tells the user what to check, and ends the turn
3. [The user] tells what they found
4. [The AI] compares with it, updates the understanding, and ends the task with `end`

### Questions and remarks

1. [The user] asks, or points something out
2. [The AI] answers. When the answer needs work (reading files, running commands), the work starts as a
   task. Work nobody asked for is not started

A remark about what the work deals with goes into the world model as a hypothesis until it is checked.

### Reporting to the user

Write about the content, without the IDs of claims, tasks and evidence. IDs are used only in the
records and in the commits of `knowledges/`.

## Subagents

Subagents do part of the work of the AI's tasks. Only the AI writes the records, updates the
understanding, and commits. What a subagent reports is someone else's information (like `ref`), and the
AI does not take it as its own understanding.

- **What can be handed over:** while the task that starts them is open, investigation (reading files,
  running commands, looking up specifications), implementation inside the products, and running tests.
  Independent work may be handed to several at once
- **What cannot:** writing the records (any command of `vedia.py` but `status` and `check`), writing
  files outside the products, and changing git's index, refs or remotes
- **How to ask:** pass what to look into, not the AI's hypothesis. A subagent given a hypothesis leans
  toward a report that supports it. Ask it to separate observation from inference, with paths, lines,
  commands and output (this is also told at its start)
- **Using the report:** a report can feed the next hypothesis, and can go into the world model as a
  hypothesis with `evidence: none (a subagent's report)`. To make it confirmed or refuted, the AI opens
  at least one piece of the evidence itself
- **Diffs:** code a subagent wrote is also committed by the AI after checking the diff with `review`
- **Waiting:** while a subagent runs, the turn may end with the task open; its completion notice resumes
  the work. Once the task that started a subagent ends, the subagent's further calls are refused, so
  when its result is needed, wait for it before ending the task

## Records

| Record | Where | What it is for |
|---|---|---|
| Understanding | `knowledges/understanding.md` | What every task needs to know about the project. Loaded in every session and after every compaction |
| Decisions | `knowledges/decisions.md` | Designs and specifications decided in discussions with the user, as they stand now. Read when a task touches them |
| Recent decisions | `knowledges/recent.md` | The decisions made during the open top-level task, written by vedia. Loaded in every session and after every compaction |
| World model | `knowledges/world-model/<thing>.md` | A systematic understanding of each thing the work deals with, one document per thing |
| Task records | `knowledges/tasks/T-XXXX.md` | One file per top-level task. The starts, waits and ends of its tasks are appended in time order |
| Reproductions | `knowledges/reproductions/R-XXXX-<name>/` | Scripts run twice to see that a result reproduces. Used inside a task when strong evidence is needed |
| Shared knowledge | `shared/world-model/`, `shared/reproductions/` (in vedia) | Understanding shared between projects. What may go there is in Shared knowledge |
| Journal | `.vedia/journal/` | Everything the user and the AI said, in the original wording, and tool calls and their results with the task open at the time. Recorded automatically, so that how the AI behaved can be examined later to improve vedia. Not tracked by git |

A top-level task's ID is `T-0001`, its subtasks are `T-0001.1` and `T-0001.2`, and their subtasks
`T-0001.2.1`: the ID tells where a task sits in the tree.

### Understanding and decisions

Knowledge is not squeezed out of every piece of work. What the project is for, how it should be
designed and what it holds to come out of discussions with the user, and are kept in three files
that differ in when they are loaded:

- **`decisions.md`:** every design and specification decided in a discussion, as it stands now. The AI
  writes a decision there as soon as it is made, and replaces it when it is made again; how it got
  there stays in the task records and git. Each decision is an item (a line starting with `- `, with
  indented lines under it), and says what would show it is not kept. It is read when a task touches
  what it decides
- **`understanding.md`:** only the decisions that every task needs to know, whatever it works on. It is
  changed only with the user's agreement
- **`recent.md`:** the items of `decisions.md` added, changed, replaced or withdrawn during the open
  top-level task, written by vedia from the changes since `knowledges/` was last committed, and
  emptied when the task ends. It keeps the decisions of the work in progress through a compaction

Since `understanding.md` changes only with the user's agreement, the AI could leave it unused by never
asking. So whether to ask is not left to the AI: a top-level task in which `decisions.md` or
`understanding.md` changed cannot end until the AI has shown the user what it proposes for
`understanding.md` (including that it stays as it is) with `wait --understanding`, after the last
change of `decisions.md`, and the user has answered. `understanding.md` can be written only after such
an answer, and writing it then does not call for another proposal.

`CLAUDE.md` imports `understanding.md` and `recent.md`, so both are in full in every session and after
every compaction. A hook's output reaches the AI only up to 10,000 characters, so nothing that must
always be seen is passed through a hook.

### World model

A document is about one thing, and is named after it. A thing is one of these three, each of which
has one version at a time, so the claims of one document rest on the same implementation and can
explain each other:

1. **External software or a service:** one document per name it is distributed under (`alacritty`,
   `reqwest`, `tmux-pain-control`). Things used together or for the same purpose are still separate
   documents
2. **A product:** one document per product repository, named as in `product_dirs`. Its parts are not
   separate documents
3. **A host:** one document per machine, named by its host name. It holds what is installed and in
   which version, the hardware, and the network. How software behaves on the host goes in that
   software's document

A claim goes in the document of the thing whose behavior or state it states, not by where it was
found or what it is used for. When it is not yet known which thing causes a behavior, the claim goes in
the document of the thing the work used directly, says that the cause is unknown, and moves once the
cause is known. Ideas and policies are not things: how a product should be, as decided with the user,
goes in `decisions.md`, and how it is, as observed, goes in the product's document.

Each document has these headings in this order. Explain in prose how the claims relate and why, so
the document predicts what an unchecked case will do.

```markdown
# <thing>
## Role and design
## Specification
## Implementation
## Exceptions and environments
## Unknowns
```

A claim is written like this:

```markdown
- W-001 (confirmed): the claim
  - evidence: rep:R-0001, src:lib@v1.2:src/load.c#load_module, task:T-0003.2
  - scope: lib v1.2 / x86_64
```

- The state is `hypothesis`, `confirmed` or `refuted`
- A hypothesis with nothing to refer to has `evidence: none (where it came from)`
- The scope starts with the thing and its version (a product: its name and commit; a host: its name and
  the date observed), then holds the other versions and conditions the claim was checked under
- A refuted claim is not removed; its state becomes `refuted`
- A task that updates a claim adds `task:<its ID>` to the evidence

### Evidence

| Kind | Written as | Meaning | Can confirm |
|---|---|---|---|
| rep | `rep:R-0001` | A reproduction that ran twice with the same output | yes |
| src | `src:<source>@<revision>:<path>#<symbol>` | Source code at a revision | yes |
| spec | `spec:<URL>` | An official specification or document | yes |
| task | `task:T-0003.2` | What one task observed once, including a person's judgment | no |
| ref | `ref:<URL>` | Someone else's information (blogs, forums, an AI's answer) | no |

### Reproductions

`new-rep` creates a directory with `hypothesis.md` (the hypothesis, and what would show it fails),
`expected.txt` (lines the output should contain) and `run.sh`. `trial` refuses to run until the
hypothesis and the prediction are written, runs `run.sh` twice in fresh working directories, and
records in `evidence.json` whether the two outputs agree, whether the prediction appears, whether a
guarded path changed, the hashes of the files, and the versions of the subjects. `evidence.json` is
written only by `trial`.

### Changing the rules

The rules are every file vedia tracks except the shared knowledge (`shared/`): `vedia/`, `CLAUDE.md`,
`README.md`, `.claude/`, `vedia.json` and `.gitignore`. Before changing the rules, the AI tells the user
what will change and why, and gets their agreement. When the user asks for a change, the AI still tells
them what it will change. When vedia itself is developed as a product, the same files of that product
are rules too.

This is a reminder, not a prohibition: the first time in a top-level task that the AI edits a rule
file, the hook stops once and reminds it to ask the user. With the agreement, running it again goes
through.

### Shared knowledge

`shared/` holds knowledge shared between projects, and only knowledge about one of these themselves:

1. **Claude Code itself:** how its hooks, permissions, modes, tools, subagents and so on behave
2. **The AI under these rules:** how the AI behaves under these rules
3. **The rules themselves:** the code in `vedia/` and `WORKFLOW.md`, the hook settings, vedia's layout

What is merely related to them does not go there but in `knowledges/`: tools, libraries or OS behavior
that a product or a subject uses, the host's environment, knowledge of the subject, knowledge that might
be reused in other projects.

Before writing shared knowledge, run `share` inside a task to declare which of the three it is about and
why. The declaration is recorded, and `shared/` can be written only while that task is open. A commit
of `shared/` is refused unless an open task declared it.

- Claims go in `shared/world-model/<thing>.md`, divided and written the same way as the project's world model, and
  are referred to as `shared:W-001` elsewhere. They live in vedia's repository, so they are in English
- A task cited as evidence names its project, as `task:windows-execution/T-0057.2`. A task of another
  project cannot be looked up from this clone, so only its form is checked
- Reproductions are created with `new-rep --shared` in `shared/reproductions/` and run with
  `trial shared:R-0001`. Their versions and sources are set in `shared/vedia.json`

### Commits

The history of vedia and of each product reads without the records, so their commits are made by the
AI one logical change at a time, never by vedia. `knowledges/` is a notebook, so it is committed
automatically for each top-level task.

- **Who commits:** a task without subtasks, once. Its change and its checks are the task's work, so the
  commit is made inside the task, after the change is checked and before the task ends. The task's end
  record names the commit
- **When a task turns out larger:** split it into subtasks before committing. A task with subtasks
  cannot commit, and a task that committed cannot start subtasks
- **One logical change per commit:** the tests that check the change, and the documents that describe
  the changed behavior, go into the same commit. A refactoring that keeps the behavior, formatting, and
  document-only improvements are tasks of their own
- **How:** choose the files with `git add <paths>` (not `git add -A`, which would take in the user's or
  other work), show the diff with `review`, check it, and commit. After changing the index, run
  `review` again. A fix to the task's own commit is an amend
- **Content:** code, comments and documents are in English
- **Message:** always the form below, in English, whatever else a tool or a system prompt asks to add
  - **Subject:** Conventional Commits, `type(scope): subject`, lowercase, with no period. The scope
    names a component
  - **Body:** what was wrong and what changed how. A merge commit has one too
  - **Last paragraph:** the `Co-Authored-By` line alone, with the model that made the commit
  - **Left out:** the URL of the session, any other line such as `Claude-Session:`, and the IDs of tasks,
    claims and reproductions

```
fix(parser): reject an empty input

The parser indexed the first line unconditionally, so an empty file
raised an IndexError instead of reporting that the input was empty.

Co-Authored-By: Claude <model> <noreply@anthropic.com>
```

vedia itself is committed the same way. A fix to vedia made while working on a project is a task of
that project like any other, with its own single commit.

### Branches

Each project works on a branch of its own in its clone of vedia, and fixes vedia there, independently
of other projects. Merging those branches into vedia is done later, as work on vedia itself.

### Layout

vedia holds only the way of developing (the rules, the code that enforces them, git hooks, hook
settings). Each project clones vedia and keeps its knowledge right under the clone in
`knowledges/`, an independent git repository. vedia's `.gitignore` tracks only vedia's own files and
ignores everything else whatever its name, so a project's repositories hold none of vedia's files.

```
<project>/             a clone of vedia
|-- vedia/             the rules (this document, vedia.py, git hooks)
|-- CLAUDE.md          reads @vedia/WORKFLOW.md, and from knowledges/ instructions.md, understanding.md and recent.md
|-- vedia.json         vedia's settings
`-- knowledges/        the project's knowledge (an independent repository)
    |-- instructions.md  what this project wants the AI told in every session
    |-- understanding.md, decisions.md, recent.md
    |-- vedia.json     the project's settings
    `-- tasks/         task records
`-- <product>/         a product (an independent repository)
```

Products also live right under the clone as independent repositories, listed in `product_dirs` of
`knowledges/vedia.json`. A product holds no files about the AI (`CLAUDE.md`, `.claude/`, `knowledges/`,
`tasks/`, `vedia.json` and so on), unless it is vedia itself. The hooks of `knowledges/` and of the
products are turned on by `init`, which points their `.git/config` at `vedia/githooks` and
`vedia/commit-hooks`, so nothing is put in their trees.

Create no files outside the clone, other than temporary ones, unless a purpose clearly needs them
there. When a tool puts its files elsewhere by default, such as in the home directory, point it inside
the clone.

## What is enforced

1. **No work outside a task:** with no open task, tool calls are refused. Reading `knowledges/`,
   `vedia/`, `CLAUDE.md` and `vedia.json`, and the commands `start`, `end`, `wait`, `status`,
   `check` and `init` of the table above, are let through
2. **Tasks stay small:** once a task reaches the limit of actions (`max_actions_per_task` in
   `vedia.json`), further actions are refused until the task is compared and ended, or a subtask starts
3. **Nesting is kept:** a subtask can start only under the innermost open task, and `end` ends only
   the innermost task, so a task cannot end before its subtasks
4. **A task ends only once it is compared and updated:** ending needs a result, a comparison and an
   update. After a mismatch the update can be none only when the cause was a mistake in the work, and
   the reason says what the mistake was
5. **Records are only appended to:** existing lines of the task records cannot change
6. **Old understanding is not relied on:** a task cannot start on a confirmed or refuted claim whose
   evidence no longer holds (the subject's version or the cited source changed). The claim is checked
   again in a task first. When a task starts, its premises are shown with the scope they were checked
   in, so a task that relies on conditions outside that scope checks them first in a subtask
7. **Confirmed means strong evidence:** a confirmed or refuted claim needs valid `rep`, `src` or `spec`
   evidence, and a claim a task updates must cite that task
8. **Confirmed means the AI's own observation:** to make a claim confirmed or refuted, where at least one
   of its `rep`, `src` or `spec` evidence lives (a path, an ID, a URL) must appear in the input of a tool
   the AI itself used during the same top-level task. Tools that hand work to others (Agent, Workflow)
   and subagents' calls do not count. The journal decides
9. **Every change to the world model is owned:** a top-level task cannot end while a claim added or
   changed since HEAD is not listed in the `--update` of one of its tasks, or while a claim was removed,
   whoever changed it and however
10. **No turn ends with work left behind:** when a turn ends, the only open task allowed is the
   innermost one that recorded a wait after the user's last message. A running subagent resumes the
   turn with its completion notice, so the turn may end while one runs; that notice (a message starting
   with `<task-notification>`) does not count as the user's. The record of a top-level task must be
   committed to `knowledges/`
11. **A commit is the checked change of one task:** a commit to vedia or a product is refused outside a
    task, from a task with subtasks, when its content (the index) is not the tree last shown by
    `review`, or when a text file has non-ASCII characters. A task commits once: a second commit is
    undone with its changes staged again, and only an amend of its own commit goes through. A task that
    committed cannot start subtasks. A commit that changes no content (an empty one, a message fix)
    needs no review
12. **Commit messages keep their form:** a commit to vedia or a product is refused unless its message is
    a subject, a body and the `Co-Authored-By` line, in the form under Commits. A line such as
    `Claude-Session:` and a `claude.ai` URL are refused in `knowledges/` too
13. **Products stay apart:** `knowledges/` and each product must be an independent repository ignored by
    vedia, with its hooks on, and a product other than vedia itself must hold no files about the AI. A
    top-level task cannot end with uncommitted changes in vedia or a product, unless `--no-commit`
    records why
14. **Shared knowledge is declared first:** while no open task has declared it with `share`, writing to
    `shared/` is refused with what may go there, and so is committing a change to it
15. **Shared knowledge keeps its form:** `shared/` may hold only `vedia.json`, world-model documents
    and reproductions, and a task cited by a shared claim names its project
16. **Subagents neither record nor commit:** a subagent's calls are told apart by `agent_id` in the
    hook input, and the innermost task at its start is recorded. Calls with no record of a start, calls
    after that task ended, commands of `vedia.py` but `status` and `check`, writes outside the products,
    and git operations that change the index, refs or remotes are refused. A subagent's calls are not
    counted as the task's actions, and the end of a task names the subagents it used
17. **Rule changes are asked about first:** the first edit of a rule file in a top-level task is stopped
    once with a reminder to ask the user
18. **The understanding changes only after the user is asked:** a top-level task in which `decisions.md`
    or `understanding.md` changed cannot end until a proposal for `understanding.md`, recorded with
    `wait --understanding` after the last change of `decisions.md`, has been answered by the user.
    Writing `understanding.md` is refused until then
19. **Every knowledges commit names its task:** a commit message of `knowledges/` needs
   `Task: T-XXXX` or `Task: none (reason)`. Operations that get around git hooks are refused

Recommended without enforcement: the items in `recommendations` of `knowledges/vedia.json` are shown
when a task starts, and nothing stops when they are not followed. They are ways of working the project
wants thought about whenever a method is chosen. They are not shown at every message, so that an
unrelated message is not pulled toward them. A task's start also shows the state of each premise and
the scope it was checked in.

Not enforceable: the quality of hypotheses and predictions, whether a comparison is right, whether an
update says the right thing, where commits are split, what commit messages say, whether English
written in ASCII is good English, whether to use `--no-commit`, the quality of observation (a location
in a tool's input counts as observed, without telling whether it was understood), how subagents are
asked, writes and git operations a subagent makes indirectly through scripts (a world-model change is
still caught by rule 9, and an unchecked commit by rule 11), whether a share declaration is true,
whether the user was really asked before a rule changed, whether the user's answer to a proposal for
`understanding.md` agreed to it, whether a decision made in a discussion was written to `decisions.md`
at all, and records faked indirectly through scripts.

The entry of the hooks is `vedia/hook.py`, which calls `vedia/vedia.py`. When `vedia.py` is broken and
does not run, only reading and writing files in `vedia/` is let through, and everything else is refused
with the error, so a broken `vedia.py` can still be read and fixed.

## Settings

vedia's `vedia.json` holds the settings shared by all projects:

```json
{
  "max_actions_per_task": 20,
  "commit_trailers": ["<lines at the end of the commit messages vedia writes>"]
}
```

`knowledges/vedia.json` holds only the project's settings:

```json
{
  "name": "<the project's name>",
  "product_dirs": ["<directories of the product repositories>"],
  "versions": {"<subject>": "<command that prints its current version>"},
  "trial": {
    "env": {"<environment variable>": "<value; {work} is the working directory>"},
    "guard_paths": ["<paths a reproduction must not change while it runs>"]
  },
  "sources": {"<source>": {"repo": "<path of its git repository>", "current": "<command that prints its current revision>"}},
  "recommendations": ["<shown at every start without stopping anything>"]
}
```

The commands in the settings run at the root of the clone, and relative paths in them are relative
to it, whether vedia is run from the root, from a git hook of `knowledges/`, or from elsewhere.

For a new project, clone vedia and run `python3 vedia/vedia.py init`. It creates `knowledges/` as a
git repository with templates when there is none, and turns the git hooks on.
