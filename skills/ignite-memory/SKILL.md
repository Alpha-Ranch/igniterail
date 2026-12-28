---
name: ignite-memory
description: Build and query the local repository index before broad source exploration.
---

# IgniteRail local memory

Start with `igniterail memory status`. Status exits 0 for a fresh index and 2 when the index is missing, stale, or invalid. JSON output distinguishes the states from command errors.

- `igniterail memory build` creates the index and a repository digest.
- `igniterail memory update` refreshes the index and reuses symbols from unchanged files. Run it after a build slice or when status reports stale.
- `igniterail memory query "<question>" --limit 12` ranks symbols, paths, headings, docstrings, and recorded notes.
- `igniterail memory explain "<symbol>"` shows definitions and bounded cross-file references. Verify relevant results against source before editing.
- `igniterail memory note --decision "<decision>" --lesson "<lesson>"` appends at least one dated decision or lesson and refreshes the digest.

Every subcommand accepts `--dir <repository>` and `--json`. If the CLI is unavailable, read `.igniterail/memory/MEMORY.md` for the last indexed SHA, likely entry points, detected test commands, and recent notes. Compare the digest SHA with the current checkout before relying on it. Keep shared project knowledge in the established project knowledge system.
