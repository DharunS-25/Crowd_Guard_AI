# Pull requests for main

Push work to a feature branch and open a pull request into `main` when it is
ready. The [ruleset](main.json) targets only `refs/heads/main`. It requires
a pull request with no minimum approval count and no bypass actors. Other
branches keep their existing permissions.

## One-time setup by a repository administrator

Committing the JSON alone leaves GitHub settings unchanged.

1. Open [repository rulesets](https://github.com/DharunS-25/Crowd_Guard_AI/settings/rules) and check for an existing equivalent rule.
2. Choose **New ruleset → Import a ruleset** and select `.github/rulesets/main.json`.
3. Check that enforcement is **Active**, only `main` is targeted and a pull request is required. Click **Create**.
4. Check the active rules for each branch with the commands below. The new
   `pull_request` rule should appear only for `main`.

```sh
gh api repos/DharunS-25/Crowd_Guard_AI/rules/branches/main
gh api repos/DharunS-25/Crowd_Guard_AI/rules/branches/feature-branch
```

See [GitHub's ruleset import guide](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/managing-rulesets-for-a-repository#importing-a-ruleset).
