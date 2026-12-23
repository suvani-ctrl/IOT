"""Deterministic polling helper — replaces fragile `time.sleep(...)` calls."""

from __future__ import annotations

import time
from typing import Callable, TypeVar

T = TypeVar("T")


def wait_for(
    predicate: Callable[[], T],
    *,
    timeout: float = 5.0,
    interval: float = 0.05,
    description: str = "condition",
) -> T:
    """Repeatedly call `predicate()` until it returns a truthy value or times out.

    Why use `wait_for` instead of `time.sleep(2)`?
      - Faster: returns the instant the condition becomes true (usually < 50ms).
      - Less flaky: keeps waiting up to `timeout` on slower CI machines.
      - Clearer failures: raises TimeoutError naming what condition never converged.
    """
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None

    while time.monotonic() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:
            # Keep polling if the predicate encounters a transient error (e.g. not yet created).
            last_error = exc
        time.sleep(interval)

    msg = f"Timed out after {timeout:.2f}s waiting for {description}."
    if last_error is not None:
        msg += f" Last error: {type(last_error).__name__}: {last_error}"
    raise TimeoutError(msg)
