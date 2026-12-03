# Legacy feedback state synchronization

The beta now tracks each report in one public issue. Private details go through
the hatte contact form with that issue URL; no private issue or state
synchronization is needed. The script below is retained only for earlier
private-issue experiments and must not be used for the current beta workflow.

Public bug reports are the source of truth. Private issues contain supporting
details, with an optional **Public issue URL** form field linking their parent.

With the maintainer's existing GitHub CLI login, preview state changes:

```sh
python3 tools/feedback/sync_issue_state.py --private-repo OWNER/PRIVATE_REPO
```

Add `--apply` to mirror public Open/Closed state to the explicitly linked private
issues. The command checks repository visibility first. It does not write to the
public repository and does not copy titles, bodies, comments, attachments or
labels. Private issues without the explicit URL field are skipped.

No automatic schedule or synchronization credential has been configured.
Unattended GitHub Actions execution would need a separately authorized GitHub
App or other cross-repository credential. The normal GITHUB_TOKEN is scoped to
its workflow repository. Never repurpose a developer's existing token by copying
it into a workflow secret.

Tests:

```sh
python3 -m unittest discover -s tools/feedback -p 'test_*.py'
```
