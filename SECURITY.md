# Security policy

## Reporting a vulnerability

Please report security issues privately through GitHub: open the
repository's **Security** tab and choose **Report a vulnerability**
(private vulnerability reporting), rather than filing a public
issue. Include what you found, how to reproduce it, and the impact
you expect. You should get a response within a few days.

## Scope notes

This is a static site: no server code, no accounts, no database,
and the pages load no external assets. The realistic issue classes
are therefore content injection through a future change (including
through a refreshed upstream data file rendered without escaping),
a compromised dependency or action in the build pipeline, and
anything accidentally committed to the repository. Reports about
any of those are welcome. The data checkers hold no secrets: they
probe public sources and open tracking issues with the workflow's
own token, and no API key is required by design.
