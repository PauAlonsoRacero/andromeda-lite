@AGENTS.md

# Claude Code specifics

- Start any task that touches more than one file in plan mode and stop after presenting the plan. Implementing needs a new request from the user.
- One task per session. Use /clear between unrelated tasks. After two failed corrections, /clear and rewrite the prompt instead of trying a third time.
- The permission rules in .claude/settings.json are enforced by Claude Code in every permission mode. If one blocks something legitimate, say so; do not look for a way around it.
