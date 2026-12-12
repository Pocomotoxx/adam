#!/usr/bin/env bash
# Publish the EuroJackpot lab state to its own branch. It never forces a push: when the remote moved,
# it fetches the fresh state, rebases the new records on top, and tries again.
#
# The push is authenticated with EJ_TOKEN, which is given only to the publish steps. The checkout
# keeps no credentials (persist-credentials: false), so the model-call step, which handles the
# provider secrets, has no token or stored credential that could write to the repo.
set -euo pipefail

state="$1"
message="$2"
identity=(-c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com")

push_auth=()
if [ -n "${EJ_TOKEN:-}" ]; then
  header="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$EJ_TOKEN" | base64 | tr -d '\n')"
  push_auth=(-c "http.https://github.com/.extraheader=${header}")
fi

cd "$state"
git add -A
if git diff --cached --quiet; then
  echo "Nothing to publish"
  exit 0
fi
git "${identity[@]}" commit -q -m "$message"

for attempt in 1 2 3 4; do
  if git "${push_auth[@]}" push origin HEAD:refs/heads/eurojackpot-lab; then
    echo "commit=$(git rev-parse HEAD)" >> "${GITHUB_OUTPUT:-/dev/null}"
    exit 0
  fi
  echo "Push rejected (attempt $attempt); checking the fresh remote state"
  git fetch --no-tags origin eurojackpot-lab
  if ! git "${identity[@]}" rebase FETCH_HEAD; then
    git rebase --abort
    echo "Rebase conflict; refusing to overwrite the remote"
    exit 1
  fi
done
echo "Could not publish after several attempts"
exit 1
