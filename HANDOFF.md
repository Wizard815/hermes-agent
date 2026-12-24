# Handoff: hermes-agent

For any model or person picking this repo up without the earlier chats. Written 2026-12-24. Code and docs in this repo win over this page when they differ.

Wizard's fork of Hermes Agent, used inside Hermes Studio.

## Read first
- `AGENTS.md`: layout and rules.
- `homelab/` docs.
- Handoff share: `memory/studio.md`.

## Where things stand
- PR 5 (getmytools) is merged to `main`. A Studio rebuild brings it live.

## Next steps
- Optional: the Hermes side of getmytools has no shortlist or examples yet; Studio-cli's does.
- Merge upstream when wanted, with a merge commit.

## Build and check
- `pytest tests/<area>` for what you change. The full suite is large.

## Don't
- Don't squash upstream merges.
- Don't add a second model that drives the browser. Wizard chose one model.
- Don't put addresses, hostnames, logins, people's names or keys in this repo. Secrets live in environment files on the servers; docs name the variable only.
- Don't deploy, restart or change live settings without Wizard's OK. Tag the running image first so there is a way back.

## The rest of the notes
The full handoff (all systems, live paths, per-topic notes, project memory) is on the homelab NAS share: `HomeLab/handoff/START-HERE.md`. It isn't in this repo because it holds private details.
