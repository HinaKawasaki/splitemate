# Contributing to SplitMate

Thank you for considering a contribution to SplitMate.

## Before you begin

- Review [README.md](README.md), [README.zh-CN.md](README.zh-CN.md),
  [docs/使用注意事项.md](docs/使用注意事项.md), and [SECURITY.md](SECURITY.md).
- For security vulnerabilities, do not open a public issue. Use GitHub private vulnerability reporting
  (Security → Report a vulnerability).
- For substantial changes or new features, open an issue first to discuss scope and design.

## Development environment

The CI workflow runs the test suite with Python 3.12.

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

For the Flet desktop runtime, see "Client runtime download" in [README.md](README.md). A copy of the
runtime archive can be placed in `vendor/`.

Do not commit databases, generated labels, export files, credentials, or real laboratory data. The
included `.gitignore` excludes common local artifacts.

## Running tests

```bash
python tests/run_all.py
```

The suite starts and stops the server automatically and uses a temporary database. All tests must pass
before a pull request is opened. Add tests for new behavior and bug fixes.

## Code and documentation conventions

- Follow the style of the surrounding code and keep changes focused.
- Avoid adding dependencies unless necessary; explain the need in the pull request.
- Keep database changes backward-compatible and update the schema version and migration tests where
  applicable.
- [README.md](README.md) is the English entry point and [README.zh-CN.md](README.zh-CN.md) is the Chinese
  version. Keep both in sync when user-facing behavior or setup instructions change.
- Use a neutral, technical register in documentation and avoid colloquial expressions.
- Use relative Markdown links and verify that referenced files exist.
- Do not include internal deployment addresses, production records, or personal information in code,
  tests, fixtures, screenshots, or documentation. Use placeholder data such as `CELL_LINE_X`.
- Preserve the boundary between device configuration (`config.toml`) and process parameters (database,
  `effective_from`).

## Commit messages

- Use a short imperative summary line. Descriptive prefixes such as `feat:`, `fix:`, `docs:`, `test:`,
  and `chore:` are encouraged.
- Include the motivation in the body when it is not obvious.
- Do not include sensitive information in commit messages.

## Pull requests

- Describe the problem and the proposed change.
- Note test results and any manual verification.
- Update documentation and tests as needed.
- Ensure CI passes.

## License

By contributing, you agree that your contributions will be licensed under the MIT License
(see [LICENSE](LICENSE)).
