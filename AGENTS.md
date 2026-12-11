# Agent Instructions

This repository is scanned by Wiz on every pull request. The `wiz-pipeline-full-*[bot]` posts a **Wiz Scan Summary**
comment and one inline review comment per finding (SAST, secrets, IaC, vulnerabilities), each with a rule ID and
remediation guidance.

## Handling Wiz comments

After opening or pushing to a pull request, wait for the scan and read every bot comment:

```bash
gh pr view <number> --comments
gh api repos/{owner}/{repo}/pulls/<number>/comments
```

For each **inline finding comment**:

1. Fix the finding in the code and push to the PR branch. The bot re-scans on every push and resolves what is fixed.
2. Reply to that comment explaining what you changed, or, if you believe it is a false positive, why.

Do **not** reply to the **Wiz Scan Summary** comment.

## Never bypass Wiz

- Never reply `#wiz_ignore`, add a `.wiz` exception or create an Ignore Rule on your own.
- If a finding is a false positive, explain why in your reply and let AppSec (`@ebanx/appsec`) decide.
- Report any remaining findings to the requester in the PR description.
