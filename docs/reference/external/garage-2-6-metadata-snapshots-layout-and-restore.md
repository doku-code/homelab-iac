---
id: REF-garage-2-6-metadata-snapshots-layout-and-restore
title: "Garage 2.6 metadata snapshots: layout and restore"
summary: What Garage v2.6.0 writes as a metadata snapshot (one file per engine in a UTC-time directory) and how it goes back in place; the upstream recovery page differs.
type: library-reference
status: current
importance: 3
technology: Garage (S3-compatible object store), its metadata database (LMDB through heed, or SQLite)
version: "Garage v2.6.0 (source read on the main-v2 branch; tag v2.6.0 not read)"
source: https://github.com/deuxfleurs-org/garage/tree/main-v2/src/db
source_authority: official
verified: 2026-12-23
created: 2026-12-23
updated: 2026-12-23
tags: [reference, external, garage, lmdb, sqlite, backup, restore]
related_tasks: []
related_milestones: []
related_implementations: [scripts/garage-restore.py, ansible/playbooks/restore-exercise-garage.yml]
---

<!--
Library/SDK reference: the subset that matters to this project, pinned to a version.
Label statements: [verified: source], [observed: project], [inferred], [unverified].
-->

# Garage 2.6 metadata snapshots: layout and restore

## Purpose

What a metadata snapshot of Garage is on disk, so that the restore exercise (`scripts/garage-restore.py
pick-metadata`, `ansible/playbooks/restore-exercise-garage.yml`) and the recovery steps of the
[Garage guide](../../guides/garage.md) put it back in the shape Garage opens (#796).

## Usage in this project

Garage writes a snapshot every hour into `metadata_snapshots_dir` (`/mnt/fast-pool/garage/metadata-snapshots`, #720).
The restore exercise's fallback path (`GARAGE_RESTORE_METADATA=snapshot`) picks the newest complete one from the
replica's clone and starts a throwaway Garage from it.

## Key APIs

| Piece | What it does |
|-------|--------------|
| `src/model/snapshot.rs` | The snapshot's directory: `metadata_snapshots_dir` (default `<metadata_dir>/snapshots`) joined with the UTC time, RFC 3339 to the second (`2026-12-23T05:19:28Z`); then `garage.db.snapshot(&new_path)` [verified: source] |
| `Engine::db_path` (`src/db/open.rs`) | `base_path.join("db.lmdb")` for LMDB, `base_path.join("db.sqlite")` for SQLite: the same names as the live database [verified: source] |
| `LmdbDb::snapshot` (`src/db/lmdb_adapter.rs`) | `create_dir_all(base_path)`, then `copy_to_path(<base>/db.lmdb, CompactionOption::Enabled)`: LMDB's compacting copy, written as **one file** named `db.lmdb` [verified: source; observed: project, the lead on 2026-12-23: one entry `db.lmdb`, a file of 13,201,408 bytes] |
| LMDB `open_db` (same file) | `create_dir_all(path)` on `<metadata_dir>/db.lmdb`, flags `NO_READ_AHEAD` and `NO_META_SYNC` (plus `NO_SYNC` without fsync), no `NO_SUB_DIR`: the live database is the **directory** `db.lmdb/` holding `data.mdb` (and `lock.mdb`) [verified: source] |
| `SqliteDb::snapshot` (`src/db/sqlite_adapter.rs`) | `VACUUM INTO '<base>/db.sqlite'`: one compacted file [verified: source] |

## Gotchas

- **The snapshot file is not the live layout for LMDB.** The snapshot is `<time>/db.lmdb`, a file. The live
  database is `db.lmdb/`, a directory with `data.mdb` inside. Putting a snapshot back means creating `db.lmdb/` and
  copying the file to `db.lmdb/data.mdb`. LMDB creates `lock.mdb` when it opens. [inferred from the two code paths above;
  to be confirmed by the first fallback exercise, #796]
- **Garage's recovery page does not match this.** "Recovering from failures", option 2, shows
  `cp -r snapshots/<time> db.lmdb` for LMDB and `cp snapshots/<time> db.sqlite` for SQLite, as if the time-named
  entry were the database itself. With 2.6 that gives `db.lmdb/db.lmdb` (LMDB) and fails on a directory (SQLite).
  The page also says to run `garage repair -a --yes tables` after the restart; on a single node there is nothing to
  resync from. [verified: source, https://garagehq.deuxfleurs.fr/documentation/operations/recovering/, read 2026-12-23]
- **Completeness.** A ZFS snapshot taken while Garage wrote a snapshot holds the file cut short. LMDB's copy (both
  modes) writes the two meta pages first, so a cut copy is shorter than `(last page + 1) x page size` of its newest
  meta. SQLite's header gives page count x page size. `pick-metadata` checks both. [inferred: LMDB `mdb_env_copyfd1`
  and `mdb_env_copyfd0`; unverified against LMDB's source in this pass]
- **SQLite's `-wal` and `-shm`.** A database put in place beside another database's write-ahead log is not that
  database. The exercise removes the copied node's `db.sqlite-wal` and `db.sqlite-shm` with its `db.sqlite`. [inferred]

## Verification

| Date | Method | Result |
|------|--------|--------|
| 2026-12-23 | Read `src/model/snapshot.rs`, `src/db/open.rs`, `src/db/lmdb_adapter.rs`, `src/db/sqlite_adapter.rs` on the main-v2 branch (GitHub mirror) and Garage's recovery page | As above; tag v2.6.0 itself not read |
| 2026-12-23 | The lead's read-only listing of the first snapshot on TrueNAS (#796) | `2026-12-23T05:19:28Z/db.lmdb`, one file |
| — | The fallback restore exercise on a disposable VM | Not run yet: the lead runs it (#796) |
