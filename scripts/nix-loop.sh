#!/bin/bash
# Runs inside a Build PTY Check pod: how often does a trivial Nix build start,
# out of 20 tries in one pod? Each try is a new derivation, so none is cached.
. /root/.nix-profile/etc/profile.d/nix.sh 2>/dev/null || true
ok=0; fail=0
for i in $(seq 1 20); do
  expr="derivation { name = \"t$i\"; system = builtins.currentSystem; builder = \"/bin/sh\"; args = [ \"-c\" \"echo $i > \$out\" ]; }"
  if nix-build --no-out-link -E "$expr" >/dev/null 2>/tmp/err; then ok=$((ok+1)); else fail=$((fail+1)); fi
done
msg="nix builds started: $ok of 20, failed: $fail"
[ "$fail" -gt 0 ] && msg="$msg; last error: $(grep -m1 -o 'reading a line: [A-Za-z/ ]*' /tmp/err)"
echo "$msg" | tee /dev/termination-log
