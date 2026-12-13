#!/bin/bash
# Runs inside a Build Nix Check pod (see .github/workflows/build-nix-check.yaml):
# can Nix, as Kaniko runs it, build a trivial derivation in this pod?
# Findings go to the termination message (no kubelet needed to read them).
out=/tmp/out
{
  id
  grep -E "^Cap(Eff|Bnd)" /proc/self/status
  grep -E "^Seccomp:|^NoNewPrivs" /proc/self/status
  . /root/.nix-profile/etc/profile.d/nix.sh 2>/dev/null || true
  nix --version 2>&1 | head -n 1
  nix show-config 2>/dev/null | grep -E "^(sandbox|sandbox-fallback|build-users-group|filter-syscalls) "
  expr='derivation { name = "t"; system = builtins.currentSystem; builder = "/bin/sh"; args = [ "-c" "echo ok > $out" ]; }'
  echo "--- default settings"
  nix-build --no-out-link -E "$expr" 2>&1 | tail -n 4; echo "exit ${PIPESTATUS[0]}"
  echo "--- sandbox false"
  nix-build --no-out-link --option sandbox false -E "$expr" 2>&1 | tail -n 4; echo "exit ${PIPESTATUS[0]}"
  echo "--- filter-syscalls false"
  nix-build --no-out-link --option sandbox false --option filter-syscalls false -E "$expr" 2>&1 | tail -n 4; echo "exit ${PIPESTATUS[0]}"
  echo "--- no build users"
  nix-build --no-out-link --option sandbox false --option build-users-group "" -E "$expr" 2>&1 | tail -n 4; echo "exit ${PIPESTATUS[0]}"
} > "$out" 2>&1
tail -c 3800 "$out" > /dev/termination-log
