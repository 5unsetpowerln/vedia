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

## Implementation

## Exceptions and environments

## Unknowns

- Whether imports of more than 30,000 characters are cut, and where
- Whether files imported by CLAUDE.md are put back in full after an actual compaction, beyond the session observed
