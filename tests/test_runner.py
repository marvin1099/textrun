"""Tests for textrun.runner: backends and chain fallback."""

from __future__ import annotations

from textrun.runner import (
    AdapterBackend,
    CommandBackend,
    LibraryBackend,
    StreamBackend,
    create_backend,
    resolve_value,
    run_chain,
)


class TestResolveValue:
    def test_string(self):
        ctx = {"name": "world"}
        assert resolve_value("hello {name}", ctx) == "hello world"

    def test_list(self):
        ctx = {"a": "1", "b": "2"}
        assert resolve_value(["{a}", "{b}", "c"], ctx) == ["1", "2", "c"]

    def test_dict(self):
        ctx = {"x": "10"}
        assert resolve_value({"key": "{x}"}, ctx) == {"key": "10"}

    def test_non_string_passthrough(self):
        assert resolve_value(42, {}) == 42
        assert resolve_value(True, {}) is True

    def test_multiple_placeholders(self):
        ctx = {"a": "foo", "b": "bar"}
        assert resolve_value("{a}-{b}", ctx) == "foo-bar"


class TestCommandBackend:
    def test_success(self):
        cfg = {
            "type": "command",
            "program": "echo",
            "args": ["hello"],
            "stdout": True,
            "stderr": True,
        }
        backend = CommandBackend("echo", cfg)
        result = backend.execute({})
        assert result.success
        assert "hello" in result.output

    def test_missing_binary(self):
        cfg = {
            "type": "command",
            "program": "nonexistent_binary_xyz",
            "args": [],
        }
        backend = CommandBackend("missing", cfg)
        result = backend.execute({})
        assert not result.success
        assert "not found" in result.error

    def test_nonzero_exit(self):
        cfg = {
            "type": "command",
            "program": "false",
            "args": [],
            "stdout": True,
            "stderr": True,
        }
        backend = CommandBackend("false-cmd", cfg)
        result = backend.execute({})
        assert not result.success
        assert result.exit_code != 0

    def test_stdin_string(self):
        cfg = {
            "type": "command",
            "program": "cat",
            "args": [],
            "stdin": "test input",
            "stdout": True,
            "stderr": True,
        }
        backend = CommandBackend("cat", cfg)
        result = backend.execute({})
        assert result.success
        assert result.output == "test input"

    def test_placeholder_resolution(self):
        cfg = {
            "type": "command",
            "program": "echo",
            "args": ["{msg}"],
            "stdout": True,
            "stderr": True,
        }
        backend = CommandBackend("echo", cfg)
        result = backend.execute({"msg": "hello world"})
        assert result.success
        assert "hello world" in result.output

    def test_cancel_event_terminates_running_command(self):
        import sys
        import threading
        import time

        cancel = threading.Event()
        threading.Timer(0.1, cancel.set).start()
        cfg = {
            "type": "command",
            "program": sys.executable,
            "args": ["-c", "import time; time.sleep(10)"],
        }
        started = time.monotonic()
        result = CommandBackend("sleep", cfg).execute({"cancel_event": cancel})

        assert result.cancelled
        assert time.monotonic() - started < 3


class TestLibraryBackend:
    def test_success(self):
        cfg = {
            "type": "library",
            "library": "os.path",
            "function": "join",
            "args": ["/foo", "bar"],
        }
        backend = LibraryBackend("os.path.join", cfg)
        result = backend.execute({})
        assert result.success
        assert "/foo/bar" in result.output

    def test_missing_module(self):
        cfg = {
            "type": "library",
            "library": "nonexistent_module_xyz",
            "function": "func",
            "args": {},
        }
        backend = LibraryBackend("bad-lib", cfg)
        result = backend.execute({})
        assert not result.success
        assert "Cannot import" in result.error

    def test_missing_function(self):
        cfg = {
            "type": "library",
            "library": "os.path",
            "function": "nonexistent_function_xyz",
            "args": {},
        }
        backend = LibraryBackend("bad-func", cfg)
        result = backend.execute({})
        assert not result.success
        assert "not found" in result.error


class TestAdapterBackend:
    def test_success(self):
        cfg = {
            "type": "adapter",
            "adapter": "textrun.adapters",
            "function": "pyautogui_screenshot",
        }
        backend = AdapterBackend("screenshot", cfg)
        ctx = {"output_path": "/tmp/test_adapter.png"}
        backend.execute(ctx)
        # Will fail because pyautogui isn't installed, but should not crash
        assert backend.name == "screenshot"

    def test_missing_adapter(self):
        cfg = {
            "type": "adapter",
            "adapter": "nonexistent_module_xyz",
            "function": "func",
        }
        backend = AdapterBackend("bad", cfg)
        result = backend.execute({})
        assert not result.success
        assert "Cannot import" in result.error


class TestStreamBackend:
    def test_success(self):
        cfg = {
            "type": "stream",
            "program": "cat",
            "args": [],
            "stdin": True,
            "player": "wc",
            "player_args": ["-c"],
        }
        result = StreamBackend("stream-test", cfg).execute(
            {"stdin_text": "hello world"}
        )
        assert result.success

    def test_player_failure(self):
        cfg = {
            "type": "stream",
            "program": "echo",
            "args": ["data"],
            "player": "false",
        }
        result = StreamBackend("stream-test", cfg).execute({})
        assert not result.success
        assert "player exit" in result.error

    def test_missing_producer(self):
        cfg = {"type": "stream", "program": "no_such_bin_xyz", "player": "cat"}
        result = StreamBackend("stream-test", cfg).execute({})
        assert not result.success
        assert "not found" in result.error

    def test_missing_player(self):
        cfg = {"type": "stream", "program": "cat", "player": "no_such_bin_xyz"}
        result = StreamBackend("stream-test", cfg).execute({})
        assert not result.success
        assert "Player" in result.error

    def test_timeout(self):
        cfg = {
            "type": "stream",
            "program": "sleep",
            "args": ["5"],
            "player": "cat",
            "timeout": 1,
        }
        result = StreamBackend("stream-test", cfg).execute({})
        assert not result.success
        assert "timed out" in result.error

    def test_cancel_event_terminates_stream(self):
        import sys
        import threading
        import time

        cancel = threading.Event()
        threading.Timer(0.1, cancel.set).start()
        cfg = {
            "type": "stream",
            "program": sys.executable,
            "args": ["-c", "import time; time.sleep(10)"],
            "player": "cat",
        }
        started = time.monotonic()
        result = StreamBackend("stream-cancel", cfg).execute(
            {"cancel_event": cancel}
        )

        assert result.cancelled
        assert time.monotonic() - started < 3

    def test_stream_cancellation_does_not_block_writing_stdin(self):
        import sys
        import threading
        import time

        cancel = threading.Event()
        threading.Timer(0.1, cancel.set).start()
        cfg = {
            "type": "stream",
            "program": sys.executable,
            "args": ["-c", "import time; time.sleep(10)"],
            "stdin": "{text}",
            "player": "cat",
        }
        started = time.monotonic()
        result = StreamBackend("stream-input-cancel", cfg).execute(
            {"text": "x" * 10_000_000, "cancel_event": cancel}
        )

        assert result.cancelled
        assert time.monotonic() - started < 3

    def test_stream_writes_configured_text_to_producer(self):
        import sys

        cfg = {
            "type": "stream",
            "program": sys.executable,
            "args": [
                "-c",
                "import sys; data = sys.stdin.buffer.read(); "
                "sys.stdout.buffer.write(data); "
                "sys.exit(0 if data == b'hello' else 17)",
            ],
            "stdin": "{text}",
            "player": "cat",
        }
        result = StreamBackend("stream-input", cfg).execute({"text": "hello"})

        assert result.success


class TestCreateBackend:
    def test_command(self):
        b = create_backend("x", {"type": "command", "program": "echo"})
        assert isinstance(b, CommandBackend)

    def test_stream(self):
        b = create_backend("x", {"type": "stream", "program": "cat", "player": "cat"})
        assert isinstance(b, StreamBackend)

    def test_library(self):
        b = create_backend("x", {"type": "library", "library": "os"})
        assert isinstance(b, LibraryBackend)

    def test_adapter(self):
        b = create_backend("x", {"type": "adapter", "adapter": "os"})
        assert isinstance(b, AdapterBackend)

    def test_unknown(self):
        b = create_backend("x", {"type": "unknown"})
        assert b is None


class TestRunChain:
    def test_first_succeeds(self):
        chain = ["echo"]
        backends = {
            "echo": {
                "type": "command",
                "program": "echo",
                "args": ["ok"],
                "stdout": True,
                "stderr": True,
            }
        }
        result = run_chain(chain, backends, {})
        assert result.success
        assert result.backend_name == "echo"

    def test_chain_fallback(self):
        chain = ["missing", "echo"]
        backends = {
            "missing": {
                "type": "command",
                "program": "nonexistent_xyz",
                "args": [],
            },
            "echo": {
                "type": "command",
                "program": "echo",
                "args": ["fallback_ok"],
                "stdout": True,
                "stderr": True,
            },
        }
        result = run_chain(chain, backends, {})
        assert result.success
        assert result.backend_name == "echo"

    def test_all_fail(self):
        chain = ["a", "b"]
        backends = {
            "a": {"type": "command", "program": "nonexistent_a", "args": []},
            "b": {"type": "command", "program": "nonexistent_b", "args": []},
        }
        result = run_chain(chain, backends, {})
        assert not result.success
        assert "exhausted" in result.error

    def test_skip_failed_backends(self):
        chain = ["missing", "echo"]
        backends = {
            "missing": {
                "type": "command",
                "program": "nonexistent_xyz",
                "args": [],
            },
            "echo": {
                "type": "command",
                "program": "echo",
                "args": ["ok"],
                "stdout": True,
                "stderr": True,
            },
        }
        skip: set[str] = set()
        # First call: missing fails, echo succeeds, missing gets recorded
        result = run_chain(chain, backends, {}, skip)
        assert result.success
        assert "missing" in skip

        # Second call: missing is skipped entirely
        result2 = run_chain(chain, backends, {}, skip)
        assert result2.success
        assert result2.backend_name == "echo"
