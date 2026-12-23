#!/usr/bin/env python3
"""The restore exercise of Forgejo (#761, make forgejo-restore-exercise): the replicas on backup-pool, never the live
Forgejo. (Being written: the constants come first, tests/truenas-storage.py counts the exercise's parent.)"""
POOL = "backup-pool"
PARENT = "backup-pool/forgejo-restore"
PARENT_QUOTA = 4 * 1024 ** 3   # the clones' own writes only; backup-pool's promises stay under its 75 % (tests/truenas-storage.py)
