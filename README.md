# vedia

A way to develop with Claude Code in which all work is a tree of tasks, each of which tests a
hypothesis and updates what is understood about the things the work deals with.

Each project clones this repository. The project's own knowledge lives in `knowledges/`, an
independent repository inside the clone, and each product lives in its own repository inside the
clone as well. vedia ignores both, so a clone tracks only vedia itself.

```
<project>/            a clone of vedia
|-- vedia/            the rules and the code that enforces them
|-- knowledges/       the project's knowledge (an independent repository)
`-- <product>/        a product (an independent repository)
```

The user's own `~/.claude/CLAUDE.md` is not loaded in a clone (`claudeMdExcludes` in
`.claude/settings.json`), so vedia does not depend on it. What every project needs belongs in
`vedia/WORKFLOW.md`, and what one project needs in `knowledges/instructions.md`. Plugins and hooks of the
user's own still apply.

## Developing vedia with vedia

A project can develop vedia itself as a product: clone vedia once more inside the clone, as `inner/` for
example, list it in `product_dirs` of `knowledges/vedia.json`, and run `python3 vedia/vedia.py init`.

Claude Code loads the `CLAUDE.md` of a directory as soon as it reads a file there. Without the setting
below, reading any file of `inner/` gives the AI the rules being developed next to the rules in force.
Create `.claude/settings.local.json` in the outer clone to keep them out:

```json
{
  "claudeMdExcludes": ["**/inner/CLAUDE.md"]
}
```

git does not track this file, so create it on every machine, before starting Claude Code. When the
inner clone has another name, change the pattern to match.
