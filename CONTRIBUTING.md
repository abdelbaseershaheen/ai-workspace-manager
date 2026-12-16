# Contributing to AI Workspace Manager

Thanks for helping! This project was created and is maintained by
**Abdelbaseer Shaheen** ([@abdelbaseershaheen](https://github.com/abdelbaseershaheen)).

## Ground rules

- By contributing you agree your contribution is licensed under the
  [Apache License 2.0](LICENSE) (Section 5), the same as the project.
- **Sign off every commit** (Developer Certificate of Origin, https://developercertificate.org):
  `git commit -s -m "..."`. This adds `Signed-off-by: Your Name <you@example.com>` and certifies
  you have the right to submit the code.
- Do not remove or alter the copyright and attribution in `LICENSE` and `NOTICE`.
  Significant contributors are credited in the release notes and in Git history.

## Development setup (Windows)

```powershell
py -3.12 -m venv .venv          # Python 3.12 or newer
.venv\Scripts\python -m pip install -e ".[ui,dev]"
.venv\Scripts\python -m pytest -q
```

Tests never touch your real Claude configuration: they set `AIWM_HOME` and `CLAUDE_CONFIG_DIR`
to temporary folders. Keep it that way for any new test.

## Design rules a PR must respect

1. **The collector (`src/aiwm/collector/`) runs inside every Claude Code session.** It uses the
   standard library only, never writes to stdout, and always exits 0. A hook that exits
   non-zero blocks the user's Claude session.
2. **Never re-run operations.** Restoring a session re-opens the conversation with
   `claude --resume <id>`; it never replays commands, git pushes, or database writes.
3. **Missing evidence means `unknown`, never a guess.** See `docs/STATE_MODEL.md`.
4. **Privacy:** never read `~/.claude/.credentials.json` or `sessions/*.key`; never store
   secrets; treat transcript content as untrusted data.
5. Use only documented Claude Code interfaces (hooks, CLI). Never modify the Claude executable.
6. Domain logic stays out of the UI (`ui/` calls `services/`).

## Pull requests

- One topic per PR; include tests for behaviour changes (`pytest -q` must pass).
- Explain *what* and *why* in the description, with the evidence (logs, test output).
- For larger changes, open an issue first to agree on the approach.

## Reporting bugs

Open a GitHub issue with your Windows version, Python version, Claude Code version
(`claude --version`), what you expected, and what happened. Remove any private paths,
prompts, or session content first. For security problems see [SECURITY.md](SECURITY.md).
