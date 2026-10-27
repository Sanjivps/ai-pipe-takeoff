"""Misbehaving functions for the sandbox tests, run in child processes (importable by
reference: keep this module light). See tests/test_sandbox.py and tests/test_isolation_e2e.py."""
from __future__ import annotations

import ctypes
import os
import time


def segfault(*_a, **_k):
    """Crash the process the way a bug in a C library does (SIGSEGV)."""
    ctypes.string_at(0)


def hang(*_a, **_k):
    """Never return (an endless parse loop)."""
    while True:
        pass


def hog(*_a, step_mb: int = 64, **_k):
    """Allocate and touch memory without bound."""
    chunks = []
    while True:
        chunks.append(b"\x01" * (step_mb * 1024 * 1024))
        time.sleep(0.01)


def getpid() -> int:
    return os.getpid()


def echo(*args, **kwargs):
    return args, kwargs


def fail(message: str):
    raise ValueError(message)


def imported(name: str) -> bool:
    """Whether ``name`` is already imported in this process."""
    import sys

    return name in sys.modules


def sleep(seconds: float) -> float:
    time.sleep(seconds)
    return seconds


# ------------------------------------------------------------------ child hooks
# Installed with ``sandbox.CHILD_HOOKS = [(install_fault, (target, kind, arg))]``: in every
# child started afterwards, ``module.function`` misbehaves when its ``arg``-th positional
# argument equals ``match`` (or always when ``match`` is None).

def install_fault(module: str, function: str, kind: str, position: int = -1, match=None) -> None:
    import importlib

    mod = importlib.import_module(module)
    real = getattr(mod, function)
    action = {"segfault": segfault, "hang": hang, "hog": hog, "raise": simulated_failure}[kind]

    def wrapper(*args, **kwargs):
        if match is None or (len(args) > position >= 0 and args[position] == match):
            action()
        return real(*args, **kwargs)

    setattr(mod, function, wrapper)


def simulated_failure(*_a, **_k):
    raise RuntimeError("simulated failure")


def set_attr(module: str, name: str, value) -> None:
    """Child hook: ``module.name = value`` (a constant the test lowers)."""
    import importlib

    setattr(importlib.import_module(module), name, value)


def many_sheets(*_a, **_k) -> int:
    return 9999


def mark_child(path: str) -> None:
    with open(path, "a") as fh:
        fh.write(f"{os.getpid()}\n")


def killed_once(marker: str) -> str:
    """SIGKILL this process the first time (the way the kernel's OOM killer takes a reader
    when the container runs out of memory), succeed when called again."""
    import signal

    if not os.path.exists(marker):
        with open(marker, "w") as fh:
            fh.write(str(os.getpid()))
        os.kill(os.getpid(), signal.SIGKILL)
    return "read"


def cpu_limit() -> int:
    import resource

    return resource.getrlimit(resource.RLIMIT_CPU)[0]
