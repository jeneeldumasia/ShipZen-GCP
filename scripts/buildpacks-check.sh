#!/bin/bash
# Main container of a Buildpacks Check pod (.github/workflows/buildpacks-check.yaml):
# run the Cloud Native Buildpacks detect and build phases on one of Railpack's
# public examples, as an unprivileged user under gVisor. Nothing is exported or
# pushed. Findings go to the termination message.
app=/workspace/src/examples/$EXAMPLE
mkdir -p /workspace/layers /workspace/platform/env
for kv in $BP_ENV; do echo -n "${kv#*=}" > "/workspace/platform/env/${kv%%=*}"; done
start=$(date +%s)
/cnb/lifecycle/detector -app "$app" -layers /workspace/layers -platform /workspace/platform >/tmp/detect.log 2>&1
rc=$?
if [ $rc = 0 ]; then
  /cnb/lifecycle/builder -app "$app" -layers /workspace/layers -platform /workspace/platform >/tmp/build.log 2>&1
  rc=$?
fi
{
  echo "example $EXAMPLE ($BP_ENV): exit $rc after $(( $(date +%s) - start ))s"
  grep -E "^=+ |^[a-z]+/.* [0-9.]+$|ERROR|error|fail" /tmp/detect.log | tail -n 12 | cut -c1-180
  [ -f /tmp/build.log ] && grep -E "Paketo|ERROR|error|failed|Assigning launch processes|web:" /tmp/build.log | tail -n 14 | cut -c1-180
} > /tmp/summary
cat /tmp/summary
tail -c 3800 /tmp/summary > /dev/termination-log
exit $rc
