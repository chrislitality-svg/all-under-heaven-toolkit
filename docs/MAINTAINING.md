# Maintaining: reviewing and merging pull requests

`main` is protected. A PR can merge only when CI is green (lint, tests on three OSes, secret scan) and
the code owner has approved it. Nobody pushes to `main` directly. Maintainers go through PRs too.

## Review a PR from the terminal

```bash
gh pr list                                  # open PRs
gh pr view 12 --web                         # read it in the browser
gh pr checks 12                             # CI status
gh pr checkout 12                           # test it locally on its own branch
pytest && ruff check .
gh pr review 12 --approve -b "Thanks! Checked: tests, determinism, no game data."
gh pr review 12 --request-changes -b "Please add the compare.py output against the base."
gh pr merge 12 --squash --delete-branch     # after approval + green CI
git switch main && git pull
```

## Review a PR on the website

1. Open the repository → **Pull requests** → choose the PR.
2. On **Files changed**, comment on a line with the **+** button. Use **Review changes** to approve or
   request changes.
3. When the checks are green and the PR is approved, click **Squash and merge**, then **Delete branch**.

## What to check

- [ ] No game files, packs, extracted assets, keys, emails or personal paths. CI checks this as well, but read
      the diff anyway.
- [ ] One purpose per PR. Ask for big ones to be split.
- [ ] Map steps: two runs give the same sha256, there is `mapcheck` + `compare.py` output, and the step does not
      edit a pinned file in place.
- [ ] Tests added for format or logic changes, built from synthetic data.
- [ ] Licence: the contributor agrees that the work is under the repository licence (it says so in CONTRIBUTING).

## If something sensitive gets merged

Delete it in a new commit right away, then rewrite history with `git filter-repo` and force-push. That is the one
case where a force-push is allowed. Rotate any leaked key at its provider first.
