# codeowners-check

Offline linter, owner resolver, and diff checker for GitHub and GitLab CODEOWNERS files.

[![Checks](https://github.com/bde-labs/codeowners-check/actions/workflows/checks.yml/badge.svg)](https://github.com/bde-labs/codeowners-check/actions/workflows/checks.yml) ![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue) ![Zero Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen) ![MIT License](https://img.shields.io/badge/license-MIT-green)

## Quickstart

Run directly with `uvx` or install with `pipx` (Python 3.11+, zero dependencies):

```sh
# Run without installing on your own CODEOWNERS file
uvx --from git+https://github.com/bde-labs/codeowners-check codeowners-check lint .github/CODEOWNERS --host github

# Or install as a CLI command
pipx install git+https://github.com/bde-labs/codeowners-check
codeowners-check lint .github/CODEOWNERS --host github

# Or clone the repository and run on the bundled samples
git clone https://github.com/bde-labs/codeowners-check.git && cd codeowners-check
python3 -B -m codeowners_check owners samples/github_rules.codeowners --paths samples/github_rules_paths.txt --host github
```

Example output from the bundled `samples/github_rules.codeowners` sample (exits 0):

```text
apps/github/x owners=none rule=3
apps/other/x owners=@octocat rule=2
docs/a.md owners=@docs-team rule=4
docs/b/a.md owners=none rule=none
x/apps/y owners=@apps-team rule=1
src/app.py owners=@ghost-user rule=5
```

## Overview

An offline Python 3.11+ checker for GitHub and GitLab CODEOWNERS files. No network access or dependencies are required.

Run `python3 -B -m codeowners_check lint FILE --host github`, `python3 -B -m codeowners_check owners FILE --paths PATHS --host gitlab`, or `python3 -B -m codeowners_check diff OLD NEW --paths PATHS --host github`. Use `--help` for options. Paths files contain one repository path per line. An optional roster is a JSON object with an `owners` list. Lint accepts `-` for standard input.

Findings go to standard output. Exit status is 0 for success, 1 for relevant errors, and 2 for invalid input. Run `bash check` to run the tests.

Host behavior was taken from official documentation and was not tested live against GitHub or GitLab. Four open facts were not checked: whether GitHub skips or treats negation literally, whether it skips or treats bracket patterns literally, whether it skips or treats a leading escaped hash literally, and how hosts handle behavior outside the documented pattern subset. This tool skips unsupported and invalid patterns.

## Contributing

Bug reports and feature requests are welcome in [Issues](https://github.com/bde-labs/codeowners-check/issues). Questions and general discussion belong in [Discussions](https://github.com/bde-labs/codeowners-check/discussions).
