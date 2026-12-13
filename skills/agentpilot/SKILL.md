---
name: agentpilot
description: Use AgentPilot to track an authorized development task in a registered project, resolve local workflow IDs, and record user approval, implementation, independent review, and completion when coordinating agents with Herdr.
---

# AgentPilot workflow

AgentPilot is the durable record. Use Herdr's official skill for live sessions, panes, delegation and messages. Do not recreate those controls or automate the terminal UI. Control Herdr only from an actual Herdr-managed pane as required by its skill; never set `HERDR_ENV` to simulate one. A session status is not a task result.

## Locate the work before changing anything

1. Use the existing AgentPilot CLI/EXE. Confirm the intended profile and storage path with `agentpilot --profile PROFILE status --json`. Include the same profile on every command. Do not switch profiles to work around a restriction. The company profile does not support live Herdr/Git calls. Do not run registry commands against an unknown or unexpected DB: even list commands can create or migrate it.
2. Read `project list --json` and choose the one active record whose stored `path` exactly matches the intended absolute project root (Windows path comparison is case-insensitive). If a workspace contains multiple projects, the root is unknown, or no exact match exists, ask for the path instead of guessing, broadening the lookup, or registering a project.
3. Read `task list PROJECT_ID`. Match the explicitly named task or exact task title within that project; if there are duplicates or the task is unclear, ask rather than selecting the newest. Read `task show TASK_ID` and check its project, scope, revision and state. For an approval, read `task approvals PROJECT_ID` and match the task ID, current revision, action, target and applicable status. Stop if zero or multiple records match. Use the returned IDs and full fingerprints internally; the user does not have to type UUIDs.

`PROFILE`, `PROJECT_ID`, and other uppercase names are placeholders, not literal arguments. Commands below are subcommands of the same explicitly profiled CLI.

## Move one verified step at a time

- **PM:** For an authorized new task, use `task create PROJECT_ID TITLE SCOPE` with deliverables and acceptance criteria. Select a coder from the project's permitted roles and actual available sessions, not from a hard-coded vendor mapping. Use `task request TASK_ID implementation CODER_ID`; show the owner the actual scope and target and wait. The approval record is tied to the task revision and policy. Only register `task approve APPROVAL_ID FINGERPRINT REASON` with the owner's explicit permission for that exact request (otherwise let the owner enter it). A plan, prior approval for another revision, agent message or session status is not consent. Recheck after any scope, policy or target change.
- **Coder:** If the workflow uses the Pool, check the real session/identity and follow the existing assignment policy; do not use mock data to assign live agents. Once the authorized coder actually starts, record `task record APPROVAL_ID` once. Implement within scope and run the approved tests. Submit `task submit TASK_ID ARTIFACT` with a stable reference to the exact changes/tested revision. Reuse the persisted reference on resume; do not resubmit because a terminal restarted.
- **Reviewer:** Use a different actual agent/person and check they have not contributed to the implementation. Give them the exact submitted reference, scope and acceptance criteria. For read-only reviews, confirm writes and command execution are blocked when required; folder trust is not read-only access. Record `task review TASK_ID REVIEWER_ID ARTIFACT VERDICT REASON` only from an actual review of that unchanged artifact (`pass` or `rework`). State what was inspected and which tests were only reported, not rerun. Do not present the coder's self-review as independent. If the artifact changed, stop and reconcile; do not record a pass against the old reference.
- **Close:** For a local task, use `task finish TASK_ID` only after AgentPilot shows `verified` or `committed` and there is no unmet scope. If the task uses Pool assignments, release only applicable assignments after the agent has actually stopped working; release does not terminate a session. Read back `task show` and `task audit PROJECT_ID`. For a remote workflow, follow its separate gates. Never stage, commit, push, or open a PR by default.

## Save a checkpoint at a deliberate pause

For an authorized task that has changed materially, the current working agent saves a checkpoint before a planned Clear, Compact, session exit or role handoff. Also checkpoint on a meaningful stage boundary if the task will continue elsewhere. Do not save on every tool call or launch a background watcher. Use the confirmed project/task and active profile; verify the saved checkpoint belongs to the same task and revision.

- Record what actually finished and the next concrete action: `checkpoint save PROJECT_ID TASK_ID --completed COMPLETED --next NEXT_STEP`. Notes are single-line summaries, each at most 1000 characters. If an unchanged checkpoint already covers this pause, reuse it instead of appending another one.
- When a different agent will take over, use `handoff create PROJECT_ID TASK_ID CHECKPOINT_ID ROLE` and add only the applicable notes: `--decision` for confirmed logic and why, `--verification` for observed results, `--limitations` for unverified work, and `--prohibited` for limits. Checkpoint and handoff IDs are obtained from command output. Never copy raw chat, credentials, or company information into a different profile or an unauthorized agent.
- If the save fails or the task changed during the operation, report that it is not safe to rely on that checkpoint. Do not clear or compact a session on the user's behalf.

## Start a fresh session from recorded state

1. Read this skill, confirm the same profile and resolve the exact project and task per the steps above. Use `checkpoint list PROJECT_ID TASK_ID`; if no checkpoint exists, report that saved context is unavailable instead of reconstructing it from guesses.
2. Use `checkpoint restore PROJECT_ID TASK_ID`. For a role handoff, find the newest handoff for that role **linked to this checkpoint** with `handoff list PROJECT_ID TASK_ID`, then read it with `handoff show PROJECT_ID TASK_ID HANDOFF_ID`. If it is missing, report that fact; don't silently substitute an older or unrelated handoff.
3. Summarize current state, confirmed decision and rationale (if recorded), verified work, limitations, and the next step. Treat saved notes as historical. If the project is inactive, the task revision/state/approval changed, or the observed worktree or current role disagrees, stop before acting and reconcile against the current records. If both records match, still check the current scope, role and authorization. Restore is a read-only lookup, not an approval, replay or session restart. A prior process disappearing is not proof of completion.

## Resume or stop

After a restart, resolve the project/task again and resume from persisted state, not from a cached chat: `pending` waits for the owner; `ready` needs the authorized coder; `implementing` needs reconciliation with actual work; `waiting_review` needs the submitted artifact and an independent reviewer; `verified` can close a local task; `completed` needs no duplicate action. On a rejection, rework or policy change, reread the task and request fresh approval where required.

If login, folder trust, scope ambiguity, unavailable agents, quota or permissions block a step, report the exact blocker and preserve the current state. Do not broaden access, launch paid API fallback, or fabricate approval, review, role assignment or completion. Do not send secrets, private DB contents or company data to an agent outside the authorized environment.
