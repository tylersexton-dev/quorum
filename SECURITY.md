# Security policy

## Report a vulnerability

Report vulnerabilities through GitHub private vulnerability reporting on this repository. Never open a public issue, pull request or discussion about a vulnerability.

1. Open the [private vulnerability report form](https://github.com/tylersexton-dev/quorum/security/advisories/new) for this repository.
2. Describe the issue, the affected commit, the steps to reproduce it, and the impact you expect.

## Supported versions

| Version | Supported |
| --- | --- |
| `main` | Yes |

Quorum has no releases yet. Fixes land on `main`.

## Scope

These reports are in scope:

- A flaw in the code or configuration in this repository: the `quorum` package, `.github/`, `Dockerfile`, `docker-compose.yml` and `Makefile`.
- A way around a control that the [threat model](docs/threat-model.md) marks `enforced`. Examples are a workflow that runs untrusted code with write access, an action or image that is not pinned, a committed secret, or an image that runs as root.
- A way around a control that a later phase lands, once it lands. Examples are an injected instruction that an agent follows, a restricted chunk that reaches a caller without clearance, or a script that runs in the demo page.

These reports are out of scope:

- A vulnerability in a third-party service or upstream project, such as the Anthropic API, Voyage, GitHub Actions, pgvector or Phoenix. Report it upstream. If Quorum's use of the component makes Quorum exploitable, that use is in scope.
- A wrong or weak answer with no security impact. Open a regular issue.
- An attack that needs control of the maintainer's machine or GitHub account.

## Response

Quorum has one maintainer. You get an acknowledgment within 7 days. Updates and questions go in the private advisory.

## Threat model

The [threat model](docs/threat-model.md) lists Quorum's trust boundaries, its assets, and every control with the phase that lands it.
