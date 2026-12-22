"""Safe subprocess helpers with bounded timeouts."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

MAX_OUTPUT_CHARS = 16_000


def _clip(value: str | None, limit: int | None = MAX_OUTPUT_CHARS) -> str:
    if not value:
        return ""
    if limit is None or len(value) <= limit:
        return value
    return value[:limit] + "\n...[truncated]"


@dataclass
class CommandResult:
    args: list[str]
    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and self.error is None

    def to_dict(self) -> dict:
        data = asdict(self)
        data["ok"] = self.ok
        return data


def command_exists(command: str) -> bool:
    return shutil.which(command) is not None


def run(
    args: Sequence[str],
    *,
    timeout: float = 10.0,
    input_text: str | None = None,
    cwd: Path | None = None,
    max_output_chars: int | None = MAX_OUTPUT_CHARS,
) -> CommandResult:
    """Run a command without a shell and convert failures into a result object."""
    argv = [str(arg) for arg in args]
    try:
        completed = subprocess.run(
            argv,
            input=input_text,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return CommandResult(
            args=argv,
            returncode=None,
            error=f"command not found: {argv[0]}",
        )
    except subprocess.TimeoutExpired as exc:
        return CommandResult(
            args=argv,
            returncode=None,
            stdout=_clip(
                exc.stdout if isinstance(exc.stdout, str) else "",
                max_output_chars,
            ),
            stderr=_clip(
                exc.stderr if isinstance(exc.stderr, str) else "",
                max_output_chars,
            ),
            error=f"command timed out after {timeout:g}s",
            timed_out=True,
        )
    except OSError as exc:
        return CommandResult(args=argv, returncode=None, error=str(exc))

    return CommandResult(
        args=argv,
        returncode=completed.returncode,
        stdout=_clip(completed.stdout, max_output_chars),
        stderr=_clip(completed.stderr, max_output_chars),
    )
