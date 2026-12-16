# Security policy

Please report vulnerabilities privately, not in public issues:

- GitHub: use **Security → Report a vulnerability** on this repository, or
- Email the maintainer, Abdelbaseer Shaheen: abdelbaseershaheen4553@gmail.com

Include the affected version, steps to reproduce, and impact. You will get a reply as soon as
possible. Please allow time for a fix before disclosing publicly.

Scope notes: the app installs global Claude Code hooks (only with the user's consent) and keeps
a local SQLite database under `%LOCALAPPDATA%\AIWorkspaceManager`. Anything that could block a
Claude session, leak prompt/command contents, or read Claude credentials is in scope.
