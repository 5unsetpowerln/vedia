# claude-code

## Role and design

Claude Code puts three kinds of text into the model's context besides the conversation: CLAUDE.md
with the files it imports, the output of hooks, and the summary a compaction leaves. They differ in
how much of them reaches the model. A hook's output is capped, and what goes over the cap is saved to
a file the model is never asked to read. CLAUDE.md and its imports are not capped the same way, and the
project's CLAUDE.md is read again from disk after a compaction. So what must be in the context in every
session and after every compaction belongs in files imported by CLAUDE.md, not in a hook's output
(W-001, W-002).

## Specification

- W-001 (hypothesis): The standard output of a SessionStart hook reached the model up to its end at 8,000 characters, and did not at 12,000, 30,000 or 100,000 characters (a marker at the end was not found). After a compaction in a session of the aidev project automatic-aidev, the 45 KB output of its SessionStart hook was replaced by the path of a saved file and a 2 KB preview. The documentation caps additionalContext and plain stdout at 10,000 characters, saves longer output to a file with a preview of the first 2,000 characters, and does not ask the model to read that file (as reported by a subagent; the page was not opened directly)
  - evidence: task:vedia/T-0001.1 (carried over from what the aidev project automatic-aidev observed in its experiment E-0118, before vedia existed)
  - scope: claude-code 2.1.346 / Linux / --model haiku / one run per size. Whether the cap is exactly 10,000 characters was not checked
- W-002 (hypothesis): A marker written in the project's CLAUDE.md, and a marker at the end of a 30,000-character file the CLAUDE.md imports with @, both reached a claude -p model. With a 100,000-character file the model did not report the marker (truncation or a miss by the model, not told apart). In a session of automatic-aidev, WORKFLOW.md (28,152 bytes), imported by CLAUDE.md, was in the context in full after a compaction. The documentation says the project-root CLAUDE.md is read again from disk and put back after a compaction (as reported by a subagent)
  - evidence: task:vedia/T-0001.1 (carried over from what the aidev project automatic-aidev observed in its experiment E-0118, before vedia existed)
  - scope: claude-code 2.1.346 / Linux / --model haiku / one run each. In a working directory under /tmp, the project's CLAUDE.md itself was not loaded; under /mnt/data it was
- W-003 (hypothesis): Claude Code keeps one JSON Lines transcript per session under ~/.claude/projects/<the working directory with / as ->/. It held the user's messages, the model's replies and the tool calls with their results, with the original wording and timestamps. A message sent while the model was working is not a user row but an attachment of type queued_command. Thinking blocks of the conversation were there but empty. Texts Claude Code put in itself were marked: isMeta on a Stop hook's feedback, isCompactSummary on the summary of a compaction, and an origin of kind task-notification on a completion notice. In two compacted sessions the rows before the compaction were still in the same file, and new rows followed them. Many rows also carry fields about the account, so a whole transcript is not fit to be copied elsewhere. Of 219 transcripts over all projects of the host, the oldest was last changed 29 days before, which fits a deletion after 30 days, the default remembered for cleanupPeriodDays (the documentation was not opened)
  - evidence: task:vedia/T-0006, task:vedia/T-0007.1
  - scope: claude-code 2.1.346 / Linux / one session, read while it was running, and two compacted sessions of another project, of which only the kinds of rows were read / cleanupPeriodDays not set in the user's settings.json
- W-004 (hypothesis): The input of every hook tried (SessionStart, UserPromptSubmit, PostToolUse, Stop, SessionEnd) has transcript_path, the session's transcript. Rows are written to it with a delay: at UserPromptSubmit of the first message the file did not exist yet, and at PostToolUse the reply before the tool call and the call itself were still missing. At Stop everything was there, including the last reply, which Stop also passes as last_assistant_message
  - evidence: task:vedia/T-0007.1
  - scope: claude-code 2.1.346 / Linux / claude -p --model haiku / one session with one tool call
- W-005 (confirmed): The setting claudeMdExcludes skips CLAUDE.md files whose absolute path matches one of its glob patterns. It works at any settings layer, and only a managed CLAUDE.md cannot be excluded. With "**/.claude/CLAUDE.md" in the .claude/settings.json of a clone of vedia, the user's ~/.claude/CLAUDE.md was no longer in the context in 3 of 3 sessions, while WORKFLOW.md, imported by the project's CLAUDE.md, still was. Without it both were there in 3 of 3. The CLAUDE.md of a directory inside the project, with what it imports, comes into the context once a file of that directory is read (3 of 3), and a pattern such as "**/inner/CLAUDE.md" in .claude/settings.local.json keeps it out (3 of 3)
  - evidence: spec:https://code.claude.com/docs/en/memory.md, task:vedia/T-0008, task:vedia/T-0011.2
  - scope: claude-code 2.1.346 / Linux / claude -p --model haiku, asked which files it saw / a clone under /mnt/data. Under /tmp the project's CLAUDE.md was not loaded with or without the setting
- W-006 (hypothesis): Long instruction files are followed less well. The documentation says to aim for under 200 lines per CLAUDE.md, that longer ones may reduce adherence, that imported files count the same, and that of two instructions that contradict each other Claude may pick either. How large the effect is was not measured
  - evidence: spec:https://code.claude.com/docs/en/memory.md, task:vedia/T-0008
  - scope: the documentation as of 2026-12-12 / claude-code 2.1.346

## Implementation

## Exceptions and environments

## Unknowns

- Whether imports of more than 30,000 characters are cut, and where
- Whether files imported by CLAUDE.md are put back in full after an actual compaction, beyond the session observed
- Whether transcripts are deleted after 30 days
- Whether the last reply is always in the transcript at Stop, beyond the one session observed
