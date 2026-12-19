"""The supervisor daemon: lifecycle, loop decisions and CLI wiring."""

from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import threading
from pathlib import Path

import pytest

import llm_rosetta_ext.argo.tunnel as tunnel
from llm_rosetta_ext.argo.tunnel import (
    CommandResult,
    TunnelConfig,
    TunnelError,
    TunnelState,
    _acquire_supervisor_lock,
    _build_parser,
    _launch_supervisor_process,
    _pid_is_supervisor,
    _process_argv,
    _read_profile,
    _read_supervisor_record,
    _run_supervisor_daemon,
    _start_supervisor,
    _stop_supervisor,
    _supervise,
    main,
)


@pytest.fixture(autouse=True)
def _hermetic_ssh(monkeypatch, tmp_path):
    monkeypatch.setattr("llm_rosetta_ext.argo.tunnel._ssh_g", lambda *a, **k: {})
    monkeypatch.setattr("llm_rosetta_ext.argo.tunnel._SSH_G_CACHE", {})
    monkeypatch.setenv("LLM_ROSETTA_HOME", str(tmp_path))


class FakeTunnel:
    """A Tunnel stand-in returning scripted states and recording calls."""

    def __init__(
        self,
        states,
        *,
        start_error: Exception | None = None,
        prober_ok: bool = True,
        start_outcomes=None,
    ) -> None:
        self._states = iter(states)
        self.start_error = start_error
        self.prober_ok = prober_ok
        self._start_outcomes = (
            list(start_outcomes) if start_outcomes is not None else None
        )
        self.starts = 0
        self.status_calls = 0

    def status(self) -> str:
        self.status_calls += 1
        return next(self._states)

    def start(self) -> CommandResult:
        self.starts += 1
        if self._start_outcomes is not None:
            outcome = self._start_outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        if self.start_error is not None:
            raise self.start_error
        return CommandResult(0, "forward added")

    def prober(self, bind: str, port: int) -> bool:
        return self.prober_ok


def _config(tmp_path: Path) -> TunnelConfig:
    return TunnelConfig(user="someone", port=10801, state_dir=tmp_path)


def test_supervisor_re_adds_a_dropped_forward_on_an_idle_master(monkeypatch, tmp_path):
    config = _config(tmp_path)
    fake = FakeTunnel([TunnelState.IDLE])
    logs: list[str] = []
    monkeypatch.setattr(tunnel, "_owns_master", lambda c: True)
    code = _supervise(
        config,
        tunnel=fake,  # type: ignore[arg-type]
        interval=0,
        max_cycles=1,
        logger=logs.append,
    )
    assert code == 0
    assert fake.starts == 1
    assert any("re-added forward" in line for line in logs)
    record = _read_profile(tmp_path)
    assert record is not None
    assert record["forward"] is True
    assert record["owned"] is True


def test_supervisor_leaves_a_forwarding_tunnel_alone(tmp_path):
    config = _config(tmp_path)
    fake = FakeTunnel([TunnelState.FORWARDING])
    logs: list[str] = []
    code = _supervise(
        config,
        tunnel=fake,  # type: ignore[arg-type]
        interval=0,
        max_cycles=1,
        logger=logs.append,
    )
    assert code == 0
    assert fake.starts == 0
    assert logs == []


def test_supervisor_exits_when_the_master_needs_manual_auth(tmp_path):
    config = _config(tmp_path)
    fake = FakeTunnel([TunnelState.ABSENT])
    logs: list[str] = []
    code = _supervise(
        config,
        tunnel=fake,  # type: ignore[arg-type]
        interval=0,
        max_cycles=1,
        logger=logs.append,
    )
    assert code == 1
    assert fake.starts == 0
    assert any("run auth" in line for line in logs)


def test_supervisor_exits_on_a_wedged_socket(tmp_path):
    config = _config(tmp_path)
    fake = FakeTunnel([TunnelState.WEDGED])
    logs: list[str] = []
    code = _supervise(
        config,
        tunnel=fake,  # type: ignore[arg-type]
        interval=0,
        max_cycles=1,
        logger=logs.append,
    )
    assert code == 1
    assert any("wedged" in line for line in logs)


def test_supervisor_logs_a_failed_repair_and_keeps_checking(tmp_path):
    config = _config(tmp_path)
    fake = FakeTunnel(
        [TunnelState.IDLE, TunnelState.IDLE],
        start_error=TunnelError("bind failed"),
    )
    logs: list[str] = []
    code = _supervise(
        config,
        tunnel=fake,  # type: ignore[arg-type]
        interval=0,
        max_cycles=2,
        logger=logs.append,
    )
    assert code == 0
    assert fake.starts == 2
    assert sum("check failed" in line for line in logs) == 2
    assert _read_profile(tmp_path) is None


def test_supervisor_gives_up_after_consecutive_failures(tmp_path):
    config = _config(tmp_path)
    fake = FakeTunnel(
        [TunnelState.IDLE] * 4,
        start_error=TunnelError("bind failed"),
    )
    logs: list[str] = []
    code = _supervise(
        config,
        tunnel=fake,  # type: ignore[arg-type]
        interval=0,
        logger=logs.append,
    )
    assert code == 1
    assert fake.starts == 3
    assert fake.status_calls == 3
    assert any("giving up after 3 consecutive failures" in line for line in logs)


def test_a_successful_repair_resets_the_failure_count(monkeypatch, tmp_path):
    config = _config(tmp_path)
    monkeypatch.setattr(tunnel, "_owns_master", lambda c: True)
    fake = FakeTunnel(
        [TunnelState.IDLE] * 5,
        start_outcomes=[
            TunnelError("transient-1"),
            TunnelError("transient-2"),
            CommandResult(0, "forward added"),
            TunnelError("transient-3"),
            CommandResult(0, "forward added"),
        ],
    )
    logs: list[str] = []
    code = _supervise(
        config,
        tunnel=fake,  # type: ignore[arg-type]
        interval=0,
        max_cycles=5,
        logger=logs.append,
    )
    assert code == 0
    assert fake.starts == 5
    assert not any("giving up" in line for line in logs)


def test_a_stop_event_ends_the_loop_without_a_check(tmp_path):
    config = _config(tmp_path)
    fake = FakeTunnel([])
    stopped = threading.Event()
    stopped.set()
    assert (
        _supervise(
            config,
            tunnel=fake,  # type: ignore[arg-type]
            stop_event=stopped,
            logger=lambda _message: None,
        )
        == 0
    )
    assert fake.status_calls == 0


def test_only_one_supervisor_lock_can_be_held(tmp_path):
    config = _config(tmp_path)
    fd = _acquire_supervisor_lock(config)
    assert fd is not None
    try:
        assert _acquire_supervisor_lock(config) is None
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def test_start_supervisor_reuses_a_supervisor_for_the_same_tunnel(
    monkeypatch, tmp_path
):
    config = _config(tmp_path)
    record = {
        "pid": 123,
        "socket": str(config.socket),
        "port": config.port,
        "bind": list(config.bind),
    }
    calls: list[object] = []
    monkeypatch.setattr(tunnel, "_live_supervisor_record", lambda c: record)
    monkeypatch.setattr(
        tunnel, "_stop_supervisor", lambda c: calls.append("stop") or True
    )
    monkeypatch.setattr(
        tunnel, "_launch_supervisor_process", lambda c: calls.append("launch") or 456
    )
    assert _start_supervisor(config) == (123, False)
    assert calls == []


def test_start_supervisor_replaces_one_for_a_different_tunnel(monkeypatch, tmp_path):
    config = _config(tmp_path)
    record = {
        "pid": 123,
        "socket": str(config.socket),
        "port": config.port,
        "bind": ["127.0.0.2"],
    }
    calls: list[object] = []
    monkeypatch.setattr(tunnel, "_live_supervisor_record", lambda c: record)
    monkeypatch.setattr(
        tunnel, "_stop_supervisor", lambda c: calls.append("stop") or True
    )
    monkeypatch.setattr(
        tunnel, "_launch_supervisor_process", lambda c: calls.append("launch") or 456
    )
    assert _start_supervisor(config) == (456, True)
    assert calls == ["stop", "launch"]


def test_start_supervisor_spawns_when_none_is_live(monkeypatch, tmp_path):
    config = _config(tmp_path)
    monkeypatch.setattr(tunnel, "_live_supervisor_record", lambda c: None)
    monkeypatch.setattr(tunnel, "_launch_supervisor_process", lambda c: 456)
    assert _start_supervisor(config) == (456, True)


def test_stop_supervisor_signals_and_clears_the_record(monkeypatch, tmp_path):
    config = _config(tmp_path)
    monkeypatch.setattr(tunnel, "_live_supervisor_record", lambda c: {"pid": 321})
    killed: list[tuple[int, int]] = []
    monkeypatch.setattr(tunnel.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    monkeypatch.setattr(tunnel, "_pid_alive", lambda pid: False)
    cleared: list[int | None] = []
    monkeypatch.setattr(
        tunnel,
        "_clear_supervisor_record",
        lambda c, pid=None: cleared.append(pid),
    )
    assert _stop_supervisor(config) is True
    assert killed == [(321, signal.SIGTERM)]
    assert cleared == [321]


def test_stop_supervisor_without_a_live_record_is_a_no_op(monkeypatch, tmp_path):
    config = _config(tmp_path)
    monkeypatch.setattr(tunnel, "_live_supervisor_record", lambda c: None)
    cleared: list[int | None] = []
    monkeypatch.setattr(
        tunnel,
        "_clear_supervisor_record",
        lambda c, pid=None: cleared.append(pid),
    )
    assert _stop_supervisor(config) is False
    assert cleared == [None]


def test_launch_supervisor_spawns_a_detached_hidden_process(monkeypatch, tmp_path):
    config = _config(tmp_path)
    captured: dict[str, object] = {}

    class FakePopen:
        def __init__(self, argv, **kwargs):
            captured["argv"] = argv
            captured["kwargs"] = kwargs
            self.pid = 789

    monkeypatch.setattr(tunnel.subprocess, "Popen", FakePopen)
    assert _launch_supervisor_process(config) == 789
    argv = captured["argv"]
    assert isinstance(argv, list)
    assert "--daemon-run" in argv
    assert argv[argv.index("--state-dir") + 1] == str(tmp_path)
    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs.get("start_new_session") is True
    assert kwargs.get("stdin") == tunnel.subprocess.DEVNULL


def test_daemon_entry_runs_the_loop_and_cleans_up(monkeypatch, tmp_path):
    config = _config(tmp_path)
    monkeypatch.setattr(tunnel, "_supervise", lambda c, stop_event=None: 0)
    assert _run_supervisor_daemon(config) == 0
    assert _read_supervisor_record(config) is None
    log = tmp_path / "tunnel" / "supervisor.log"
    assert "supervisor started" in log.read_text(encoding="utf-8")


def test_hidden_daemon_mode_refuses_without_a_profile(tmp_path, capsys):
    code = main(["--daemon-run", "--state-dir", str(tmp_path)])
    assert code == 1
    assert "no tunnel profile" in capsys.readouterr().err


def test_process_argv_reads_proc_cmdline(tmp_path):
    entry = tmp_path / "123"
    entry.mkdir()
    (entry / "cmdline").write_bytes(
        b"python\0-m\0llm_rosetta_ext.argo.tunnel\0--daemon-run\0"
    )
    assert _process_argv(123, tmp_path) == [
        "python",
        "-m",
        "llm_rosetta_ext.argo.tunnel",
        "--daemon-run",
    ]
    assert _pid_is_supervisor(123, tmp_path) is True
    assert _pid_is_supervisor(456, tmp_path) is False


def test_process_argv_treats_an_empty_proc_cmdline_as_unverified(tmp_path):
    entry = tmp_path / "124"
    entry.mkdir()
    (entry / "cmdline").write_bytes(b"")
    assert _pid_is_supervisor(124, tmp_path) is False


def test_process_argv_falls_back_to_ps_without_proc(monkeypatch, tmp_path):
    seen: list[list[str]] = []

    def fake_run(argv, **kwargs):
        seen.append(list(argv))
        return subprocess.CompletedProcess(
            argv,
            0,
            "python -m llm_rosetta_ext.argo.tunnel --daemon-run --state-dir /tmp\n",
            "",
        )

    monkeypatch.setattr(tunnel.subprocess, "run", fake_run)
    missing_proc = tmp_path / "no-proc"
    assert _process_argv(123, missing_proc) == [
        "python",
        "-m",
        "llm_rosetta_ext.argo.tunnel",
        "--daemon-run",
        "--state-dir",
        "/tmp",
    ]
    assert seen == [["ps", "-ww", "-p", "123", "-o", "command="]]
    assert _pid_is_supervisor(123, missing_proc) is True
    assert seen[-1] == ["ps", "-ww", "-p", "123", "-o", "command="]


def test_pid_is_supervisor_rejects_unrelated_or_unverifiable_pid(monkeypatch, tmp_path):
    missing_proc = tmp_path / "no-proc"

    def unrelated(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, "python /tmp/other.py\n", "")

    monkeypatch.setattr(tunnel.subprocess, "run", unrelated)
    assert _pid_is_supervisor(1, missing_proc) is False

    def no_ps(argv, **kwargs):
        raise FileNotFoundError("ps")

    monkeypatch.setattr(tunnel.subprocess, "run", no_ps)
    assert _pid_is_supervisor(1, missing_proc) is False


def test_pid_is_supervisor_does_not_consult_ps_when_proc_has_no_entry(
    monkeypatch, tmp_path
):
    (tmp_path / "proc").mkdir()
    called: list[list[str]] = []
    monkeypatch.setattr(
        tunnel.subprocess,
        "run",
        lambda argv, **kwargs: called.append(list(argv)),
    )
    assert _pid_is_supervisor(999, tmp_path / "proc") is False
    assert called == []


def test_auth_starts_the_supervisor_by_default(monkeypatch, tmp_path, capsys):
    original_init = tunnel.Tunnel.__init__

    def init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        self.prober = lambda *a: True

    monkeypatch.setattr(tunnel.Tunnel, "__init__", init)
    monkeypatch.setattr(tunnel.Tunnel, "master_state", lambda self: "alive")
    monkeypatch.setattr(
        tunnel.Tunnel,
        "start",
        lambda self: CommandResult(0, "forward already up"),
    )
    started: list[TunnelConfig] = []
    monkeypatch.setattr(
        tunnel, "_start_supervisor", lambda c: started.append(c) or (555, True)
    )
    assert main(["--state-dir", str(tmp_path), "auth"]) == 0
    assert len(started) == 1
    assert "supervisor started (pid=555)" in capsys.readouterr().out


def test_auth_no_daemon_skips_the_supervisor(monkeypatch, tmp_path, capsys):
    original_init = tunnel.Tunnel.__init__

    def init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        self.prober = lambda *a: True

    monkeypatch.setattr(tunnel.Tunnel, "__init__", init)
    monkeypatch.setattr(tunnel.Tunnel, "master_state", lambda self: "alive")
    monkeypatch.setattr(
        tunnel.Tunnel,
        "start",
        lambda self: CommandResult(0, "forward already up"),
    )
    calls: list[object] = []
    monkeypatch.setattr(
        tunnel, "_start_supervisor", lambda c: calls.append(c) or (555, True)
    )
    assert main(["--state-dir", str(tmp_path), "auth", "--no-daemon"]) == 0
    assert calls == []
    assert "supervisor" not in capsys.readouterr().out


@pytest.mark.parametrize("command", ["monitor", "host-ip"])
def test_removed_commands_are_no_longer_accepted(command):
    with pytest.raises(SystemExit) as caught:
        _build_parser().parse_args([command])
    assert caught.value.code == 2


def test_help_offers_no_daemon_and_hides_the_internal_mode():
    text = " ".join(_build_parser().format_help().split())
    assert "--no-daemon" in text
    assert "--daemon-run" not in text
    assert "host-ip" not in text
    assert " monitor " not in text
