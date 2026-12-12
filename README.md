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
