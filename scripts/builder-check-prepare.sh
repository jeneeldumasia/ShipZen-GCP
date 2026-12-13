#!/bin/sh
# Init container of a Builder Check pod (.github/workflows/builder-check.yaml):
# clone Railpack's public examples and write a Railpack build plan for one of
# them ($EXAMPLE) to /workspace/plan. Runs unprivileged under gVisor.
set -eu
cd /workspace
git clone -q --depth 1 https://github.com/railwayapp/railpack.git src
wget -q -O /tmp/railpack.tgz "$RAILPACK_URL"
echo "$RAILPACK_SHA256  /tmp/railpack.tgz" | sha256sum -c - >/dev/null
mkdir -p /tmp/bin && tar -xzf /tmp/railpack.tgz -C /tmp/bin railpack
mkdir -p plan
/tmp/bin/railpack prepare "src/examples/$EXAMPLE" --plan-out plan/railpack-plan.json --info-out plan/railpack-info.json >/tmp/prepare.log 2>&1 \
  || { tail -c 1500 /tmp/prepare.log > /dev/termination-log; exit 1; }
echo "plan ok"
