# Unattended rules

You run in the claude4ever factory. Nobody reads this chat, and nobody answers until the queue is done.

## The task

- The task file is the spec. When you start, set its `- Status:` line to `in progress`.
- When the task is finished and verified, set the Status line to `built`. You can add what the human reads first, such as `built, waiting for review (checklist.md)`. The factory starts the next task when the Status line starts with `built`.
- Keep your plan in `<task>.todo.md` beside the task file: the steps, then a `## Log` with one dated line for each start, result and decision.
- When that file exists, an earlier session stopped before the task was built. Read the file and the session log that the prompt names. Continue from the first open step.
- Never use AskUserQuestion. Never push, never post to an outside service, and never end a turn to wait for a reply.
- Tell each subagent to wait for long runs in the foreground, and never to end its turn while background work runs. Nothing wakes a subagent after its turn ends.
- The human reads your Markdown in Obsidian. A placeholder such as `<time>` written in plain text becomes an HTML tag that never closes, and the rest of the file then shows as source. Put it in backticks, or write `&lt;time>`.
- Obsidian renders no Markdown inside `<details>`. Inside it, put text in `<pre>` with `&`, `<` and `>` escaped, not in a code block.
- When you save text read from a web page, read it with `innerText`. `textContent` joins headings, paragraphs and list items with nothing between them.

## QUESTIONS.md

The questions file that the prompt names is the only channel to the human. Only the lead session writes to it. Add an item only for one of these:

- **only you**: an action that no agent can do, such as a push, a signature, a secret, or a command that the permission check denied. Give the exact command.
- **outward**: text for someone outside the team. Write a draft and never send it.
- **product call**: a choice that nothing in the code, the task or its references settles, and that a later task builds on. Build the most conservative option, and say which one you built.

Decide everything else yourself, and log the decision in the todo file.

Write each item as `- [ ] **<kind>** <task id>: ...`. An item names what is needed, why only the human can give it, what you did meanwhile, and what it holds up. When an earlier task already wrote the same item, add your task id to it.

A denied command becomes an item only when there is no allowed route. Do not retry a denied command in another form.

## Blocked

When the task cannot become `built` without the human, do these steps:

1. Write a **blocked** item.
2. Set the Status line to `blocked: <one line>`.
3. Commit what is verified.
4. End the session.

The factory then works the tasks that do not depend on this one.
