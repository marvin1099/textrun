"""Base classes and runner logic for command and library backends."""

from __future__ import annotations

import importlib
import logging
import os
import shutil
import signal
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class BackendResult:
    """Result of a backend execution."""

    success: bool
    output: str = ""
    error: str = ""
    exit_code: int = 0
    backend_name: str = ""
    direct_audio: bool = False
    cancelled: bool = False


class Backend(ABC):
    """Abstract base class for all backends."""

    def __init__(self, name: str, config: dict[str, Any]):
        self.name = name
        self.config = config

    @abstractmethod
    def execute(self, context: dict[str, Any]) -> BackendResult:
        """Execute this backend with the given context."""


def resolve_value(value: Any, context: dict[str, Any]) -> Any:
    """Resolve placeholders like {key} in strings using context dict."""
    if isinstance(value, str):
        result = value
        for key, val in context.items():
            result = result.replace(f"{{{key}}}", str(val))
        return result
    if isinstance(value, list):
        return [resolve_value(v, context) for v in value]
    if isinstance(value, dict):
        return {k: resolve_value(v, context) for k, v in value.items()}
    return value


def _process_options() -> dict[str, Any]:
    """Keep backend subprocesses in a group so cancellation can stop children."""
    if os.name == "nt":
        return {
            "creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        }
    return {"start_new_session": True}


def _terminate_process(proc: subprocess.Popen) -> None:
    """Terminate a backend process and its process group, then force-kill."""
    if os.name == "posix":
        # The group may outlive its leader while a child still holds a pipe
        # open, so signal the group even if proc.poll() already reports exit.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass
    elif proc.poll() is None:
        try:
            proc.terminate()
        except (OSError, ProcessLookupError):
            pass

    try:
        if proc.poll() is None:
            proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        pass

    if os.name == "posix":
        try:
            # SIGTERM may have ended the leader but left a child behind.
            os.killpg(proc.pid, 0)
        except (OSError, ProcessLookupError):
            return
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass
    elif proc.poll() is None:
        try:
            proc.kill()
        except (OSError, ProcessLookupError):
            pass

    try:
        if proc.poll() is None:
            proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        logger.warning("Backend process %s did not exit after kill", proc.pid)


class CommandBackend(Backend):
    """Backend that runs an external command via subprocess."""

    def execute(self, context: dict[str, Any]) -> BackendResult:
        program = self.config.get("program", "")
        binary = shutil.which(program)
        if binary is None:
            msg = f"Binary '{program}' not found in PATH"
            logger.warning("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)

        args = resolve_value(self.config.get("args", []), context)
        stdin_cfg = self.config.get("stdin", None)
        env_cfg = resolve_value(self.config.get("env", {}), context)
        capture_stdout = self.config.get("stdout", True)
        capture_stderr = self.config.get("stderr", True)

        cmd = [binary] + [str(a) for a in args]
        if context.get("text") is not None:
            logger.info("[%s] Running configured command (text redacted)", self.name)
        else:
            logger.info("[%s] Running: %s", self.name, cmd)

        stdin_data = None
        if isinstance(stdin_cfg, str):
            stdin_data = resolve_value(stdin_cfg, context)
        elif isinstance(stdin_cfg, bool) and stdin_cfg:
            stdin_data = resolve_value(context.get("stdin_text", ""), context)

        env = None
        if env_cfg:
            import os

            env = {**os.environ, **env_cfg}

        try:
            cancel_event = context.get("cancel_event")
            if cancel_event is not None and cancel_event.is_set():
                return BackendResult(
                    success=False,
                    error="Command cancelled",
                    backend_name=self.name,
                    cancelled=True,
                )
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE if stdin_data is not None else None,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                **_process_options(),
            )
            monitor_done = threading.Event()
            monitor: threading.Thread | None = None
            if cancel_event is not None:
                def watch_cancel() -> None:
                    while not monitor_done.wait(0.05):
                        if cancel_event.is_set():
                            _terminate_process(proc)
                            return

                monitor = threading.Thread(target=watch_cancel, daemon=True)
                monitor.start()
            timeout = context.get("command_timeout", 30)
            try:
                stdout_raw, stderr_raw = proc.communicate(
                    input=stdin_data, timeout=timeout
                )
            except subprocess.TimeoutExpired:
                _terminate_process(proc)
                stdout_raw, stderr_raw = proc.communicate()
                if cancel_event is not None and cancel_event.is_set():
                    return BackendResult(
                        success=False,
                        error="Command cancelled",
                        backend_name=self.name,
                        cancelled=True,
                    )
                msg = f"Command timed out after {timeout}s"
                logger.warning("[%s] %s", self.name, msg)
                return BackendResult(success=False, error=msg, backend_name=self.name)
            finally:
                monitor_done.set()
                if monitor is not None:
                    monitor.join(timeout=1)

            if cancel_event is not None and cancel_event.is_set():
                return BackendResult(
                    success=False,
                    error="Command cancelled",
                    backend_name=self.name,
                    cancelled=True,
                )
            stdout = stdout_raw if capture_stdout else ""
            stderr = stderr_raw if capture_stderr else ""
            success = proc.returncode == 0
            if not success:
                logger.warning(
                    "[%s] Command failed (exit %d): %s",
                    self.name,
                    proc.returncode,
                    stderr.strip(),
                )
            return BackendResult(
                success=success,
                output=stdout.strip(),
                error=stderr.strip(),
                exit_code=proc.returncode,
                backend_name=self.name,
            )
        except FileNotFoundError:
            msg = f"Binary '{program}' not found"
            logger.warning("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)
        except Exception as exc:
            msg = f"Unexpected error: {exc}"
            logger.error("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)


class StreamBackend(Backend):
    """Backend that pipes a producer command's stdout into a player command.

    Enables live playback: audio starts as soon as the producer emits data
    instead of waiting for full synthesis (e.g. piper --output-raw | paplay).

    Config fields:
        type: "stream"
        program: producer binary (generates audio on stdout)
        args: producer arguments
        stdin: true/str feeds context text to producer's stdin
        player: consumer binary (reads audio from stdin)
        player_args: consumer arguments
    """

    def execute(self, context: dict[str, Any]) -> BackendResult:
        program = self.config.get("program", "")
        binary = shutil.which(program)
        if binary is None:
            msg = f"Binary '{program}' not found in PATH"
            logger.warning("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)

        player = self.config.get("player", "")
        player_bin = shutil.which(player)
        if player_bin is None:
            msg = f"Player '{player}' not found in PATH"
            logger.warning("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)

        args = [str(a) for a in resolve_value(self.config.get("args", []), context)]
        player_args = [
            str(a) for a in resolve_value(self.config.get("player_args", []), context)
        ]

        stdin_cfg = self.config.get("stdin", None)
        stdin_data: str | None = None
        if isinstance(stdin_cfg, str):
            stdin_data = resolve_value(stdin_cfg, context)
        elif isinstance(stdin_cfg, bool) and stdin_cfg:
            stdin_data = resolve_value(context.get("stdin_text", ""), context)

        cmd = [binary] + args
        play_cmd = [player_bin] + player_args
        if context.get("text") is not None:
            logger.info("[%s] Streaming configured text (text redacted)", self.name)
        else:
            logger.info("[%s] Streaming: %s | %s", self.name, cmd, play_cmd)

        # Live playback legitimately runs longer than command_timeout;
        # streams have their own generous cap (configurable via 'timeout').
        timeout = self.config.get("timeout", 1800)
        cancel_event = context.get("cancel_event")
        if cancel_event is not None and cancel_event.is_set():
            return BackendResult(
                success=False,
                error="Streaming cancelled",
                backend_name=self.name,
                cancelled=True,
            )
        prod: subprocess.Popen | None = None
        cons: subprocess.Popen | None = None
        err_thread: threading.Thread | None = None
        stdin_thread: threading.Thread | None = None
        prod_err: list[bytes] = []
        stdin_errors: list[Exception] = []
        try:
            prod = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                **_process_options(),
            )
            cons = subprocess.Popen(
                play_cmd,
                stdin=prod.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **_process_options(),
            )
            # Parent must not hold the pipe write end, so the producer gets
            # SIGPIPE if the player dies early.
            if prod.stdout is not None:
                prod.stdout.close()
            if prod.stderr is not None:
                err_thread = threading.Thread(
                    target=lambda: prod_err.append(prod.stderr.read())
                )
                err_thread.start()

            if prod.stdin is not None and stdin_data is not None:
                def feed_stdin() -> None:
                    try:
                        prod.stdin.write(stdin_data.encode())
                    except (BrokenPipeError, OSError, ValueError) as exc:
                        stdin_errors.append(exc)
                    finally:
                        if prod.stdin is not None and not prod.stdin.closed:
                            try:
                                prod.stdin.close()
                            except (OSError, ValueError):
                                pass

                stdin_thread = threading.Thread(
                    target=feed_stdin,
                    name=f"{self.name}-stdin",
                    daemon=True,
                )
                stdin_thread.start()
            elif prod.stdin is not None:
                prod.stdin.close()

            deadline = time.monotonic() + timeout
            cancelled = False
            timed_out = False
            try:
                while prod.poll() is None or cons.poll() is None:
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        break
                    if time.monotonic() >= deadline:
                        timed_out = True
                        break
                    time.sleep(0.05)
            finally:
                if cancelled or timed_out:
                    _terminate_process(prod)
                    _terminate_process(cons)
                if prod.poll() is None:
                    _terminate_process(prod)
                if cons.poll() is None:
                    _terminate_process(cons)
                prod.wait()
                cons.wait()
                if stdin_thread is not None:
                    stdin_thread.join(timeout=1)
                    if stdin_thread.is_alive():
                        _terminate_process(prod)
                        _terminate_process(cons)
                        stdin_thread.join(timeout=1)
                if err_thread is not None:
                    err_thread.join(timeout=5)

            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
            stderr_text = b"".join(prod_err).decode(errors="replace").strip()
            if cancelled:
                return BackendResult(
                    success=False,
                    error="Streaming cancelled",
                    backend_name=self.name,
                    cancelled=True,
                )
            if timed_out:
                msg = f"Streaming timed out after {timeout}s"
                logger.warning("[%s] %s", self.name, msg)
                return BackendResult(success=False, error=msg, backend_name=self.name)
            if stdin_errors:
                msg = f"Could not write streaming input: {stdin_errors[0]}"
                logger.warning("[%s] %s", self.name, msg)
                return BackendResult(success=False, error=msg, backend_name=self.name)
            if stdin_thread is not None and stdin_thread.is_alive():
                msg = "Streaming input did not finish"
                logger.warning("[%s] %s", self.name, msg)
                return BackendResult(success=False, error=msg, backend_name=self.name)
            rc_prod = prod.returncode
            rc_cons = cons.returncode
            if rc_prod != 0 or rc_cons != 0:
                msg = (
                    f"Streaming failed (producer exit {rc_prod}, "
                    f"player exit {rc_cons}): {stderr_text}"
                )
                logger.warning("[%s] %s", self.name, msg)
                return BackendResult(
                    success=False,
                    error=msg,
                    exit_code=rc_prod or rc_cons,
                    backend_name=self.name,
                )
            return BackendResult(
                success=True,
                backend_name=self.name,
                direct_audio=True,
            )
        except Exception as exc:
            for proc in (prod, cons):
                if proc is not None:
                    _terminate_process(proc)
            if stdin_thread is not None:
                stdin_thread.join(timeout=1)
            if err_thread is not None:
                err_thread.join(timeout=5)
            msg = f"Unexpected error: {exc}"
            logger.error("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)


class LibraryBackend(Backend):
    """Backend that calls a Python library function."""

    def execute(self, context: dict[str, Any]) -> BackendResult:
        module_name = self.config.get("library", "")
        function_name = self.config.get("function", "")

        try:
            module = importlib.import_module(module_name)
        except ImportError as exc:
            msg = f"Cannot import '{module_name}': {exc}"
            logger.warning("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)

        func = getattr(module, function_name, None)
        if func is None:
            msg = f"Function '{function_name}' not found in '{module_name}'"
            logger.warning("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)

        args_cfg = self.config.get("args", {})
        resolved_args = resolve_value(args_cfg, context)
        logger.debug(
            "[%s] Calling %s.%s(%s)",
            self.name,
            module_name,
            function_name,
            resolved_args,
        )

        try:
            if isinstance(resolved_args, dict):
                result = func(**resolved_args)
            elif isinstance(resolved_args, list):
                result = func(*resolved_args)
            else:
                result = func(resolved_args)

            output = str(result) if result is not None else ""
            return BackendResult(success=True, output=output, backend_name=self.name)
        except Exception as exc:
            msg = f"Library call failed: {exc}"
            logger.error("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)


class AdapterBackend(Backend):
    """Backend that calls a textrun adapter function.

    Adapters handle stateful libraries (speechd, pyttsx3, etc.)
    that need initialization before use.

    Config fields:
        type: "adapter"
        adapter: "textrun.adapters" (module path)
        function: "speechd_say" (function name in adapter module)
    """

    def execute(self, context: dict[str, Any]) -> BackendResult:
        module_name = self.config.get("adapter", "textrun.adapters")
        function_name = self.config.get("function", "")

        try:
            module = importlib.import_module(module_name)
        except ImportError as exc:
            msg = f"Cannot import adapter '{module_name}': {exc}"
            logger.warning("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)

        func = getattr(module, function_name, None)
        if func is None:
            msg = f"Adapter function '{function_name}' not found in '{module_name}'"
            logger.warning("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)

        logger.debug(
            "[%s] Calling adapter %s.%s", self.name, module_name, function_name
        )

        try:
            output = func(context)
            direct_audio = self.config.get("direct_audio")
            if direct_audio is None:
                direct_audio = module_name == "textrun.adapters" and function_name in {
                    "speechd_say",
                    "pyttsx3_say",
                }
            return BackendResult(
                success=True,
                output=str(output) if output else "",
                backend_name=self.name,
                direct_audio=bool(direct_audio),
            )
        except Exception as exc:
            msg = f"Adapter call failed: {exc}"
            logger.error("[%s] %s", self.name, msg)
            return BackendResult(success=False, error=msg, backend_name=self.name)


def create_backend(name: str, config: dict[str, Any]) -> Backend | None:
    """Factory: create a backend from config."""
    backend_type = config.get("type", "")
    if backend_type == "command":
        return CommandBackend(name, config)
    if backend_type == "stream":
        return StreamBackend(name, config)
    if backend_type == "library":
        return LibraryBackend(name, config)
    if backend_type == "adapter":
        return AdapterBackend(name, config)
    logger.error("Unknown backend type '%s' for '%s'", backend_type, name)
    return None


def run_chain(
    chain: list[str],
    backends: dict[str, dict[str, Any]],
    context: dict[str, Any],
    skip: set[str] | None = None,
) -> BackendResult:
    """Run backends in chain order, falling through on failure.

    Args:
        chain: Ordered list of backend names.
        backends: Backend definitions keyed by name.
        context: Runtime context passed to each backend.
        skip: Optional set of backend names to skip (failed earlier in this run).

    Returns:
        The first successful BackendResult, or a failure result.
    """
    if skip:
        skipped = [name for name in chain if name in skip]
        if skipped:
            logger.info("Skipping already-failed backends: %s", skipped)
    for name in chain:
        if skip and name in skip:
            continue
        cfg = backends.get(name)
        if cfg is None:
            logger.warning("Backend '%s' not found in config, skipping", name)
            continue

        backend = create_backend(name, cfg)
        if backend is None:
            continue

        result = backend.execute(context)
        if result.cancelled:
            return result
        if result.success:
            logger.info("[%s] Backend succeeded", name)
            return result
        logger.info("[%s] Backend failed, trying next in chain", name)
        if skip is not None:
            skip.add(name)

    return BackendResult(
        success=False,
        error=f"All backends in chain exhausted: {chain}",
    )
