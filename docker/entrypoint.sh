#!/bin/sh
# Seed the persistent /data volume from the image, then run the command.
#
# /app/results and /app/evals are symlinks to /data/results and /data/evals, so everything the agent writes (the
# published atlas, watch reports, archived runs, the lessons ledger, search snapshots) survives restarts and redeploys.
#
#   - runtime state is never overwritten: files already on the volume are kept (cp without clobbering);
#   - new files from a newer image are added;
#   - DEFINITIONS are always refreshed from the image, because they belong to the code: the labelled gold set and the
#     vendored official hack data. A changed gold set therefore reaches the volume on the next deploy.
set -eu

seed=${SEED_DIR:-/app/seed}
data=${DATA_DIR:-/data}
mkdir -p "$data/results" "$data/evals"

copy_missing() {  # copy_missing SRC DST: add files that are not on the volume yet, keep existing ones
    [ -d "$1" ] || return 0
    (cd "$1" && find . -type d) | while read -r d; do mkdir -p "$2/$d"; done
    (cd "$1" && find . -type f) | while read -r f; do [ -e "$2/$f" ] || cp "$1/$f" "$2/$f"; done
}

copy_missing "$seed/results" "$data/results"
copy_missing "$seed/evals" "$data/evals"

for f in peptide/gold.jsonl official/claims.jsonl official/compounds.csv official/NOTICE.md; do
    if [ -f "$seed/evals/$f" ]; then
        mkdir -p "$(dirname "$data/evals/$f")"
        cp "$seed/evals/$f" "$data/evals/$f"
    fi
done

exec "$@"
