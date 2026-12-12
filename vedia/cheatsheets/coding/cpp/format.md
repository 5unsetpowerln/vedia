# Formatting C++

What the product already does comes first. Where it has nothing:

| When | Do |
|---|---|
| The product has no `.clang-format` | Put the style below in `.clang-format` at its root |
| `clang-format` is not set up | Put `clang-format==22.1.8` in `requirements-dev.txt` and `.venv/` in `.gitignore`, then install it as below |
| Before a commit | Format the files you changed: `.venv/bin/clang-format -i <files>` |
| Checking without changing | `.venv/bin/clang-format --dry-run -Werror <files>` fails when a file is not formatted |
| Existing code is not formatted yet | Format all of it once, in a commit of its own |
| A part reads better by hand, such as a table | Put it between `// clang-format off` and `// clang-format on` |

The style is LLVM with an indent of 4:

```yaml
BasedOnStyle: LLVM
IndentWidth: 4
AccessModifierOffset: -4
```

Install it inside the product. The version is pinned because another one may format differently, and the
cache is off because pip keeps it in the home directory:

```sh
python3 -m venv .venv
.venv/bin/pip install --no-cache-dir -r requirements-dev.txt
```
