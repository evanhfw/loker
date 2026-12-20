# Security policy

## Reporting a vulnerability

Do **not** open a public issue, pull request, or discussion for a suspected
vulnerability, and never include secrets, tokens, CV/profile content, or personal
data in reports or logs.

Report privately through GitHub Security Advisories:

- https://github.com/evanhfw/loker/security/advisories/new

Include affected component/environment, reproduction steps with synthetic data,
impact, and any suggested fix. The repository owner (`@evanhfw`) is the primary
contact and maintains the private advisory until a fix is deployed and
disclosed. For exposed credentials, follow [`docs/runbooks/secrets.md`](docs/runbooks/secrets.md)
(rotate/revoke first) and do not paste values anywhere.

## Supported versions

Only the current `main` deployment (staging + production) is supported. Security
fixes ship through the normal staging → production promotion process documented
in [`docs/deployment.md`](docs/deployment.md).

## Security documentation

- Threat model, guardrails, and staging checklist: [`docs/security.md`](docs/security.md)
- Secret handling, rotation, and scanning: [`docs/runbooks/secrets.md`](docs/runbooks/secrets.md)
- Observability/redaction: [`docs/observability.md`](docs/observability.md)
- Dependency/vulnerability alerts: Dependabot (`/.github/dependabot.yml`),
  CodeQL and gitleaks in `.github/workflows/ci.yml`, Trivy image scans in
  `.github/workflows/release.yml`, and GitHub repo settings verified with
  `scripts/github_security.sh --check evanhfw/loker`.
