#!/bin/sh
# Runs inside the Build Pod Check pod (see .github/workflows/build-pod-check.yaml).
# Writes its findings to the termination message, which the API server keeps in
# the pod's status: kubectl logs needs the kubelet, which may be out of reach.
# The app's repo address is replaced by <repo> before anything is written.
out=/tmp/out
{
  id
  ls -ld /workspace
  echo "--- dns"; nslookup github.com 2>&1 | tail -n 2
  echo "--- https"; wget -q -O /dev/null -T 15 https://github.com && echo "https ok" || echo "https failed"
  git ls-remote https://github.com/jeneeldumasia/ShipZen-GCP HEAD >/dev/null 2>&1
  echo "public ls-remote exit $?"
  git clone -q --depth=1 https://github.com/jeneeldumasia/ShipZen-GCP /workspace/p >/dev/null 2>&1
  echo "public clone exit $?"
  if [ -n "$REPO" ]; then
    echo "--- app repo, branch $BRANCH, no token"
    git ls-remote --heads "$REPO" "$BRANCH" > /tmp/o 2>&1; e=$?
    sed "s#$REPO#<repo>#g" /tmp/o | cut -c1-160 | head -n 4
    echo "app ls-remote exit $e"
    git clone -q --depth=1 --branch "$BRANCH" "$REPO" /workspace/a > /tmp/o 2>&1; e=$?
    sed "s#$REPO#<repo>#g" /tmp/o | cut -c1-160 | tail -n 4
    echo "app clone exit $e"
  fi
} > "$out" 2>&1
tail -c 3500 "$out" > /dev/termination-log
