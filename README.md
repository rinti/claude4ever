# claude4ever

`claude4ever` works through a folder of task files with Claude Code while you are away. Each task gets a fresh headless session. The tasks run in order, a task waits for the tasks it depends on, and the run stops when no task can run. Usage limits are waited out. Anything that only you can do collects in one file, `QUESTIONS.md`, so you read it once when the queue is done.

It is one Python file that uses only the standard library.

## How it works

1. claude4ever reads the queue folder. Each Markdown file with a `- Status:` line is a task.
2. It picks the first task that can run: not yet built, not blocked, and with every dependency built or done.
3. It starts `claude -p` with a prompt that names the task file, the rules in [`UNATTENDED.md`](UNATTENDED.md), your project's playbook and `QUESTIONS.md`. The session's stream goes to `logs/<id>-<n>.jsonl`.
4. The session works the task, keeps its plan in `<task>.todo.md`, and sets the task's Status line to `built` when the task is finished and verified.
5. claude4ever reads how the session ended. On `built` it goes to the next task. Otherwise a fresh session continues from the todo file, or claude4ever waits for a usage limit or an error, as [When a session fails](#when-a-session-fails) says.
6. When no task can run, it writes a summary to `logs/run.log` and stops.

## Requirements

- Python 3.12 or later.
- [Claude Code](https://code.claude.com/docs) as `claude` on `PATH`, logged in.
- macOS for the keychain login and for staying awake. On other systems, sessions use the interactive login and nothing keeps the machine awake.

## Install

```
git clone https://github.com/rinti/claude4ever ~/dev/claude4ever
ln -s ~/dev/claude4ever/claude4ever ~/.local/bin/claude4ever
```

## Try it

```
cp -R ~/dev/claude4ever/example /tmp/c4e && cd /tmp/c4e
claude4ever run
```

Two sessions run. The first writes `hello.txt`, the second writes `goodbye.txt`, and each sets its task's Status line to `built`.

## Write a queue

A task is a top-level `*.md` file with a `- Status:` line. Other files, such as a README or a checklist, are not tasks, and neither are files that end in `.todo.md`.

```
# Name change

- Status: not started.
- Depends on: 01, 03 (the upload field), 05 to 08.

What to build, and when it is done.
```

- **Id**: the file name before the first `-`, for example `07a` for `07a-name-change.md`.
- **Order**: the natural order of the file names, so `2-x` comes before `10-x`.
- **Status**: starts with `not started`, `in progress`, `built`, `done` or `blocked`.
  - A session sets `built` when the task is finished and verified.
  - You set `done` when you accept the task.
  - `built` and `done` both let dependent tasks start.
- **Depends on** (optional): ids and ranges (`05 to 08`), separated by commas. `none` and `nothing` mean no dependencies. Text in parentheses, and everything after the first `. `, is ignored.

A blocked task holds back every task that depends on it. The other tasks still run.

Write each task so that a session with no memory of the others can finish it: what to build, where, how to verify it, and what done means. Put what every task shares, such as branches, commands and checks, in a playbook (see [Settings](#settings)).

claude4ever writes these files in the queue folder:

| File | What it holds |
|---|---|
| `logs/run.log` | One line for each session start and end, and the summary at the end. |
| `logs/<id>-<n>.jsonl` | Each session's stream. Open a finished session with `claude --resume <name>-<id>-<n>`. |
| `QUESTIONS.md` | What needs you. |
| `STOP` | Written by `claude4ever stop`. |

## Commands

`<queue>` is the current folder when you leave it out.

| Command | What it does |
|---|---|
| `claude4ever start [<queue>]` | Works the queue in the background. Output goes to `logs/nohup.out`. Prints the pid. |
| `claude4ever run [<queue>]` | Works the queue in the foreground. |
| `claude4ever list [<queue>]` | Shows each task's id, state and the tasks it waits on. |
| `claude4ever stop [<queue>]` | Stops before the next session. The running session finishes first. |
| `claude4ever stop [<queue>] <id>` | Keeps going until task `<id>` can no longer run, then stops. |
| `claude4ever dashboard [<queue>] [--port N]` | Serves a read-only web page for the queue on `127.0.0.1`. Prints the URL. |

Only one run works a queue at a time. A new start deletes a `STOP` file that would end it at once. When a run is killed, the next start takes over its lock, waits for the session the killed run left running, and logs how that session ended.

## Dashboard

```
claude4ever dashboard ~/dev/project/tasks
```

The page is at `http://127.0.0.1:8484/` until you press Ctrl-C. `--port N` picks another port, and `--port 0` takes any free one.

- **Tasks**: each task in queue order, with its title, state, Status line and the tasks it waits on, as `claude4ever list` shows them. Above the list: whether a run holds the lock, the current session, and the number of open items in `QUESTIONS.md`. The page reads them again every 2 seconds.
- **A task**: click it to read the task file and its `.todo.md`, rendered as HTML. **Questions** renders `QUESTIONS.md`.
- **Live log**: the current session, with `> text` for what the assistant writes and `  Name: description` for each tool use. A tool use with no description and no file path, such as most `Bash` calls of a subagent, is left out. It starts with the last 300 lines and follows new ones. When a new session starts, it follows the new log. The end of `run.log` shows under it.
- **Stats**: figures for the run so far, read again every 30 seconds while the view is open.
  - Per task: sessions, minutes, tool calls by tool, calls in the main session and in subagents, subagents started, output tokens and cost.
  - In total: tasks built or done, the average and median minutes of a finished task, session time, usage-limit wait, and the same counts.
  - Charts: minutes per task by session, tool calls per task by tool, and tool calls per hour.

  Minutes come from the start and end lines in `run.log`, and a running session counts up to now. Tokens and cost come from the last `result` line of each session log, so a running session adds them once it writes one. The cost is the API list price the logs report, not what a subscription pays. The server reads each session log once, then only the lines added since the last read.
- **Projection**: the top of Stats says "Based on previous times per task, all tasks will be done at YYYY-MM-DD HH:MM (about X hours)". The time per task is the mean of the tasks that finished in a session, with the usage-limit wait spread over them. Each task still to run adds that mean, less the minutes it has run so far. A task that has run longer than the mean adds nothing. A task still to run is not built, done or blocked, and does not wait on a blocked task. Until a task has finished, Stats shows no projection.

The page changes nothing. The server answers only on 127.0.0.1, and it serves only the task files, their todo files, `QUESTIONS.md`, the logs and the figures it counts from them. Raw HTML in a Markdown file shows as text.

## Settings

Put a `claude4ever.toml` in the queue folder. Every key is optional. [`example/claude4ever.toml`](example/claude4ever.toml) lists them all with their defaults. The ones a project usually sets:

```toml
workspace = "/Users/me/dev/project"     # where sessions run; default: the git top level of the queue folder
playbook = ".agents/playbooks/task.md"  # your project's steps, which each session follows beside UNATTENDED.md
preflight = "git diff --quiet"          # must exit 0 before the first session
skill = ""                              # a slash command each prompt starts with; the default is "/pstack:poteto-mode"
```

Set `skill = ""` unless you use the pstack plugin, whose `/pstack:poteto-mode` is the default.

[`UNATTENDED.md`](UNATTENDED.md) holds the rules for every queue: when a session may write to `QUESTIONS.md`, how it blocks a task, and how a later session continues from the task's `.todo.md`. Put your project's own steps in the playbook, such as which branches to use, how to verify, and what to do when the task is done.

## When a session fails

- **It ends with the task unbuilt**: the next session continues from the task's `.todo.md`. After two such sessions (`sessions_per_task`), the task is blocked and gets an item in `QUESTIONS.md`.
- **It hits a usage limit**:
  - Usually the session waits for the reset itself (`CLAUDE_CODE_RETRY_WATCHDOG=1`).
  - When the session ends on the limit anyway, as it does on a spend limit, claude4ever sleeps until the limits that refused the session reset, by the `rate_limit_event` lines of its log. When two limits refused it, such as the 5-hour and the weekly limit, it waits for the later reset. A log without such a line leaves the time to the message, and a message without a time to 30 minutes.
  - A limit counts as neither an error nor a session.
- **It ends in an error, such as an expired login, or in less than 10 minutes with the task unbuilt**: claude4ever waits 20 minutes and tries again. After six errors in a row, it stops and writes an item.

## Run it unattended

- **Login**: the interactive login expires, and then every session fails. Run `claude setup-token`, then store the token with `security add-generic-password -a "$USER" -s claude-factory-oauth -w`, which asks for it. claude4ever reads the token at start and never prints it. Set `keychain` to use another keychain item, or to `""` to use the interactive login.
- **Sleep**: claude4ever keeps the Mac awake with `caffeinate` while it runs. A closed lid still puts the Mac to sleep, so keep it open and on power.
- **Permissions**: sessions run with `--permission-mode auto`. Allow your project's helper scripts by absolute path in its `.claude/settings.local.json`, so sessions can run them without a prompt.

## Tests

```
python3 -I -m unittest discover -s tests
```

A fake `claude` on `PATH` stands in for real sessions, so the tests need no account and no network.

## License

MIT. See [`LICENSE`](LICENSE).
