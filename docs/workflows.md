# Workflows

Every GitHub Actions workflow in this repo, what triggers it, and
every third-party action it uses (vendor, link, typical usage).
Update this file in the same commit as any workflow change.

## Workflow inventory

| Workflow | File | Trigger | What it does |
| --- | --- | --- | --- |
| CI | `.github/workflows/ci.yml` | Push to `main`, pull request to `main`, manual | Calls the reusable Check workflow. A newer push to the same ref cancels a still-running check. |
| Check | `.github/workflows/check.yml` | Reusable (`workflow_call`) only | The one gate list: ruff, pytest, data validation, generated-data sync check, site checks, staging build smoke test, JavaScript syntax checks. Called by CI and by Pages validate, so the two can never drift apart. |
| Pages | `.github/workflows/pages.yml` | Push to `main`, manual | Validate → build → deploy as **separate jobs** (see below). Only the staged `_site/` allowlist is published. |
| Check data updates | `.github/workflows/check-data-updates.yml` | Monthly (3rd, 14:23 UTC), manual | Runs `tools/check_updates.py` against the baselines in `data/source_metadata.json`. Changes or probe failures open or update **one** tracking issue ("Data update check: action needed"); it never edits data or commits figures. |
| Check external links | `.github/workflows/check-links.yml` | Weekly (Mondays, 14:17 UTC), manual | Runs `tools/check_links.py` over the site, README, docs, and generated data payloads. Broken links open or update **one** tracking issue ("External link check: action needed"); documented bot-blocked hosts are verify-by-hand, not breakage. |
| Release | `.github/workflows/release.yml` | Push of a `v*.*.*` tag | Verify job re-runs the full gate and checks the tag matches the newest `CHANGELOG.md` heading; release job publishes a source zip plus `SHA256SUMS.txt`. A `-` suffix (e.g. `v1.0.0-rc.1`) marks a pre-release. |

Dependabot (`.github/dependabot.yml`) is not a workflow but rides
the same rails: grouped monthly update PRs for GitHub Actions and
for the pip dev tools, so coupled bumps (the Pages upload/deploy
pair; pytest/ruff pins) arrive as one reviewable PR per ecosystem
instead of a drip. Security updates are not on that schedule.

## Why Pages is split into three jobs

Uploading the Pages artifact and deploying it from the same job
can hit GitHub's "Found 0 artifact(s)" visibility transient — the
deploy step cannot see an artifact uploaded moments earlier in the
same job. Splitting validate → build → deploy into separate jobs
is the durable fix, and a failed deploy job can then be re-run on
its own without uploading a second artifact (re-running a whole
run after a successful upload is what produces the "multiple
artifacts named github-pages" failure). Never merge upload and
deploy back into one job.

The build job stages only the allowlisted site files
(`tools/build_site.py` holds the list); uploading the repo root
would also deploy `.github/`, `tools/`, and `tests/`.

## Actions used

| Action | Version | Vendor | Link | Typical usage here |
| --- | --- | --- | --- | --- |
| `actions/checkout` | v7 | GitHub | https://github.com/actions/checkout | Check out the repo at the triggering ref in every job, always with `persist-credentials: false` so no token lingers in the workspace. |
| `actions/setup-python` | v7 | GitHub | https://github.com/actions/setup-python | Install Python 3.12 for the tools and tests (the site and tools are standard-library only; pytest/ruff come from the pinned `requirements-dev.txt`). |
| `actions/setup-node` | v7 | GitHub | https://github.com/actions/setup-node | Install Node 24 for `node --check` JavaScript syntax checks only; the site has no Node build step. |
| `actions/configure-pages` | v6 | GitHub | https://github.com/actions/configure-pages | Configure GitHub Pages for the build job (site metadata the upload step needs). |
| `actions/upload-pages-artifact` | v5 | GitHub | https://github.com/actions/upload-pages-artifact | Upload the staged `_site/` directory as the `github-pages` artifact, in the build job only. |
| `actions/deploy-pages` | v5 | GitHub | https://github.com/actions/deploy-pages | Deploy the uploaded artifact to GitHub Pages, in the separate deploy job only (`pages: write` + `id-token: write`, `github-pages` environment). |
| `softprops/action-gh-release` | v3 | softprops (community) | https://github.com/softprops/action-gh-release | Create the GitHub Release for a version tag and attach the source zip and `SHA256SUMS.txt`; suffix tags become pre-releases, missing assets fail the run. |

The reusable Check workflow (`./.github/workflows/check.yml`) is
this repo's own, not a third-party action. The checker workflows
also use the `gh` CLI preinstalled on GitHub-hosted runners to
search for, create, or comment on their single tracking issue,
authenticated with the workflow's own `GITHUB_TOKEN`
(`issues: write`); no stored secrets are used anywhere.

## Permissions and failure behavior

- Default token permissions are `contents: read` (the reusable
  Check job declares `contents: read` explicitly); only the Pages
  deploy job (`pages: write`, `id-token: write`), the release job
  (`contents: write`), and the two checkers (`issues: write`) get
  more, each scoped to its job or workflow.
- Checker runs do not fail red on findings: exit 2 (changes /
  broken links) and exit 3 (probe / extraction failure) are handled
  by the issue step, and the findings land in the step summary and
  the tracking issue. A checker that crashes before writing
  findings still opens the issue with the run log pointer.
- Release verify duplicates the Check gate steps by hand (it also
  runs the tag/CHANGELOG check, so it cannot simply call the
  reusable workflow). Add a check to `check.yml`, add it there too.
