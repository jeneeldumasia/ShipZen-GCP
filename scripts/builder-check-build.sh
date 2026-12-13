#!/bin/sh
# Main container of a Builder Check pod: build the planned example with
# rootless BuildKit and the Railpack frontend, without pushing anywhere.
# Findings go to the termination message.
start=$(date +%s)
buildctl-daemonless.sh build \
  --frontend=gateway.v0 \
  --opt "source=$RAILPACK_FRONTEND" \
  --local "context=/workspace/src/examples/$EXAMPLE" \
  --local dockerfile=/workspace/plan \
  --output type=image,name=builder-check,push=false \
  --progress=plain >/tmp/build.log 2>&1
rc=$?
{
  echo "example $EXAMPLE: exit $rc after $(( $(date +%s) - start ))s"
  grep -E "^#[0-9]+ (\[|DONE|ERROR|CACHED)|error|Error" /tmp/build.log | grep -vE "^#[0-9]+ \[internal\]" | tail -n 25 | cut -c1-200
} > /tmp/summary
cat /tmp/summary
tail -c 3800 /tmp/summary > /dev/termination-log
exit $rc
