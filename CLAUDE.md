## Clarify before acting

Ask clarifying questions until you are at least 90% confident you understand both the request and the intended approach before doing substantive work. When the ask or the plan is ambiguous, surface the ambiguity and ask rather than guessing. Prefer a quick question over building the wrong thing.

## Readable code

Write code for a human reviewer reading the PR top to bottom. Readability beats cleverness.

- Use descriptive names: `vulnerable_package`, `fixed_version`, `manifest_directory`, not `p`, `v`, `d`.
- No dense one-liners. Avoid nested comprehensions, chained ternaries, and clever `jq`/`sed`/regex in YAML. Use a
  plain loop or a few plain `if` statements instead.
- One small function per job, with a short docstring.
- Prefer plain `if` statements and small functions over abstractions. No base classes or plugin registries unless the code
  already uses them.
- Comments say why, not what. Keep them to 2 lines, 3 at most. Reasoning goes in the commit message.
- No floating divider comments, like a blank line, a one-line `# section` comment, then more blank lines.
- When a reviewer or tool suggests a dense rewrite, keep the plain version.

## Pull request titles and releases

- PR titles must be Conventional Commits: `fix: ...`, `feat: ...`, `feat!: ...` for a breaking change, or `chore:`, `docs:`, `ci:`, `test:`, `refactor:` for changes that do not ship. The `pr-title` check fails otherwise.
- Never bump the version by hand. release-please opens the release PR, and the merge bot merges it.
