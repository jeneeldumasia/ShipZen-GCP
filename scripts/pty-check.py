"""Runs inside a Build PTY Check pod (see .github/workflows/build-pty-check.yaml).

Nix (used by Nixpacks) starts every build by opening a pseudoterminal, letting
a child process write a short "ready" line to it, and reading that line from
the master side. This repeats that pattern on its own: the child writes a line
and exits, and the parent reads the master either straight away or after the
child has exited. On Linux the parent gets the line in both cases. The output
says what this kernel (runc or gVisor) gives back.
"""
import collections
import errno
import os
import tty


def trial(wait_for_child):
    master, slave = os.openpty()
    tty.setraw(slave)
    pid = os.fork()
    if pid == 0:
        os.close(master)
        os.write(slave, b"\x02\n")
        os.close(slave)
        os._exit(0)
    os.close(slave)
    if wait_for_child:
        os.waitpid(pid, 0)
    try:
        got = os.read(master, 64)
        result = "line" if got == b"\x02\n" else "other " + repr(got)
    except OSError as e:
        result = "error " + errno.errorcode.get(e.errno, str(e.errno))
    if not wait_for_child:
        os.waitpid(pid, 0)
    os.close(master)
    return result


lines = []
for mode, wait in (("read while child runs", False), ("read after child exits", True)):
    counts = collections.Counter(trial(wait) for _ in range(50))
    lines.append(f"{mode}: " + ", ".join(f"{k} x{v}" for k, v in sorted(counts.items())))
out = "\n".join(lines)
print(out)
with open("/dev/termination-log", "w") as f:
    f.write(out)
