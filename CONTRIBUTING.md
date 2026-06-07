# Contributing to gagely

Thank you for your interest in contributing. All contributions — bug reports, feature
requests, documentation improvements, and code — are welcome.

Please read this guide before opening an issue or pull request.

---

## Code of Conduct

This project follows the [Code of Conduct](CODE_OF_CONDUCT.md). By participating,
you agree to uphold its standards. Respectful communication is expected in all
project spaces.

---

## Reporting Bugs

Before opening an issue, search [existing issues](https://github.com/gyanz/gagely/issues)
to avoid duplicates.

When opening a bug report, include:

- gagely version (`pip show gagely`)
- Python version and OS
- Minimal reproducible example
- Full traceback if applicable

---

## Requesting Features

Feature requests are welcome. Open an issue describing:

- The use case — what problem does this solve?
- What the proposed API or behavior would look like
- Whether you are willing to implement it

---

## Versioning

gagely is in early/alpha development (`Development Status :: 3 - Alpha`) and
follows [Semantic Versioning](https://semver.org/) once releases stabilize:

| Version bump | Meaning |
|---|---|
| **Major** (e.g. 1.x → 2.x) | Breaking API changes |
| **Minor** (e.g. 0.1 → 0.2) | New features, backwards-compatible |
| **Patch** (e.g. 0.1.0 → 0.1.1) | Bug fixes only |

Versions are derived from git tags via `setuptools-scm` (see [README.md](README.md)).
Until a 1.0 release, minor versions may include breaking changes; these will be
called out in the relevant pull request / release notes.

---

## Submitting Pull Requests

1. Fork the repository and create a branch from `master`.
2. Make your changes. Add or update tests under `tests/` as needed.
3. Run the test suite locally: `pytest`
4. Open a pull request with a clear description of what changed and why.

For large changes, open an issue first to discuss the approach before investing
significant time.

---

## Questions

Feel free to ask questions via [email](mailto:gyanbasyalz@gmail.com) or by
opening a GitHub issue.
