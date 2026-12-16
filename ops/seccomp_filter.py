"""Write a seccomp BPF program (for bwrap --seccomp) that denies syscalls the agents never need.

    python3 ops/seccomp_filter.py OUTFILE

Uses libseccomp through ctypes (no Python bindings needed). Default action: allow; the listed
syscalls fail with EPERM (io_uring with ENOSYS, so that libuv/node falls back to threads).
"""

import ctypes
import ctypes.util
import errno
import os
import sys

DENY_EPERM = ["keyctl", "add_key", "request_key", "bpf", "userfaultfd", "perf_event_open", "ptrace",
              "process_vm_readv", "process_vm_writev", "kexec_load", "kexec_file_load", "init_module",
              "finit_module", "delete_module", "open_by_handle_at", "name_to_handle_at", "fanotify_init",
              "lookup_dcookie", "acct", "swapon", "swapoff", "reboot", "syslog", "mount", "umount2",
              "pivot_root", "move_mount", "open_tree", "fsopen", "fsmount", "fsconfig", "setns", "unshare"]
DENY_ENOSYS = ["io_uring_setup", "io_uring_enter", "io_uring_register"]

SCMP_ACT_ALLOW = 0x7FFF0000


def SCMP_ACT_ERRNO(e: int) -> int:
    return 0x00050000 | (e & 0xFFFF)


def main(out: str) -> None:
    lib = ctypes.CDLL(ctypes.util.find_library("seccomp") or "libseccomp.so.2", use_errno=True)
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_export_bpf.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    ctx = lib.seccomp_init(SCMP_ACT_ALLOW)
    if not ctx:
        raise SystemExit("seccomp_init failed")
    for names, action in ((DENY_EPERM, SCMP_ACT_ERRNO(errno.EPERM)), (DENY_ENOSYS, SCMP_ACT_ERRNO(errno.ENOSYS))):
        for name in names:
            nr = lib.seccomp_syscall_resolve_name(name.encode())
            if nr < 0:
                continue  # not on this architecture
            if lib.seccomp_rule_add(ctx, action, nr, 0) != 0:
                raise SystemExit(f"seccomp_rule_add failed for {name}")
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        if lib.seccomp_export_bpf(ctx, fd) != 0:
            raise SystemExit("seccomp_export_bpf failed")
    finally:
        os.close(fd)
        lib.seccomp_release(ctx)


if __name__ == "__main__":
    main(sys.argv[1])
