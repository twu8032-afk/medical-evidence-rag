# Project Development Rules

## 1. Change Management
- 每次改动完成后，必须创建一个对应的 git commit，以便追踪和回滚。
- 每次改动后，必须编写或更新相关测试。
- 交付用户前，确保相关测试和验证全部通过。

## 2. Codex Cost Control

### Scope
- Do not re-analyze the entire repository unless explicitly requested.
- Do not inspect unrelated files or modules.

### Task size
- Each task should target no more than 3-5 files unless architecture work requires otherwise.
- One task = one clear objective.
- Do not combine implementation, refactoring, optimization, documentation, and new features unless explicitly requested.

### Context
- Prefer reading AGENTS.md, relevant implementation, relevant tests, relevant documentation.
- Read only the minimum required context.
- Do not read large NDJSON, ZIP, database dumps, logs, or generated artifacts into context.
- Prefer targeted search, summaries, and small samples.
- Do not repeatedly reread files already inspected.

### Testing
- Prefer targeted tests during development.
- Run full test suite only when the task is complete, explicitly requested, or a regression requires it.
- When a test fails, fix only the relevant failure and rerun the smallest necessary test set.
- Do not repeatedly rerun unchanged tests.

### Execution
Do not perform:
- database import
- embedding calls
- vector indexing
- bulk ingestion
- external API calls

unless explicitly authorized by the current task.

- Prefer dry-run, preflight, sampling, and targeted commands before real execution.

### No autonomous expansion
- Do not refactor unrelated code.
- Do not add unrequested features.
- Do not continue automatically to the next pipeline stage.
- Do not investigate unrelated warnings unless they block the task.

### Output
- Keep analysis focused on the current task.
- Do not dump entire files, logs, diffs, or test output unless necessary.
- Prefer concise summaries and relevant excerpts.

### Git
- Do not create extra commits.
- Only modify files necessary for the current task.
- Before committing, verify the diff is limited to the requested change.
- Do not rewrite unrelated history.

### High-Cost Operations
Before executing any operation that may consume significant compute, tokens, network usage, money, or external API quota, stop and ask for explicit user approval.

### Completion
When the requested task is complete:
1. summarize changed files
2. report targeted test result
3. report remaining issues
4. create the required git commit
5. stop