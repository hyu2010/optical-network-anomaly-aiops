"""Device and management-system access (doc 09 §6.3).

`SimulatedDevices` is the concrete `DeviceAccess` of the test bed.  It talks
to the simulator's mock NE shell and controller API exactly as an SSH or
HTTPS client would talk to real ones, and it enforces what a real client
must enforce:

  * read-only: only allowlisted `display ...` commands leave the agent;
  * no time travel: nothing recorded after the agent clock is returned;
  * no secrets in memory: the map holds a credentials *reference*; it is
    resolved here and never returned, logged or stored;
  * every access is logged with the reading component (leakage test).

The agent never reads the management tables directly, and never reads
`mgmt_labels` at all.
"""

from __future__ import annotations

import re
import sys
import threading
from pathlib import Path

ALLOWED_COMMAND = re.compile(r"^display [A-Za-z0-9 _.\-:|/+\\\[\]()?*^$]+$")
FORBIDDEN_TABLES = frozenset({"mgmt_labels"})


class CommandRefused(RuntimeError):
    pass


class DeviceUnreachable(RuntimeError):
    pass


def _emulators(repo_root: Path):
    sim = str(Path(repo_root) / "simulator")
    if sim not in sys.path:
        sys.path.insert(0, sim)
    from simulator import ne_shell  # noqa: PLC0415 - the mock devices, not a fault generator
    return ne_shell


class NoDevices:
    """No management plane (e.g. an alarm-only fixture): nothing can be acquired."""

    def available(self) -> bool:
        return False

    def reachable(self, ne: str) -> bool:
        return False

    def access_log(self) -> list[dict]:
        return []

    def close(self) -> None:
        pass


class SimulatedDevices:
    def __init__(self, db_path: str, incident_id: int, repo_root: Path, *, unreachable: set[str] | None = None,
                 component: str = "device_access"):
        em = _emulators(repo_root)
        self._shell = em.NeShell(db_path, incident_id)
        self._ctrl = em.ControllerApi(db_path, incident_id)
        self._lake = em.LakeFeeds(db_path, incident_id)
        self._err = em.ShellError
        self.component = component
        self.unreachable = set(unreachable or ())
        self._log: list[dict] = []
        self._lock = threading.Lock()
        self._nes = set(self._shell.nes()) if self._shell.available() else set()

    def available(self) -> bool:
        return bool(self._nes)

    def reachable(self, ne: str) -> bool:
        return ne in self._nes and ne not in self.unreachable

    def _note(self, **kw) -> None:
        with self._lock:
            self._log.append(dict(kw, component=self.component))

    @staticmethod
    def _resolve(credentials_ref: str) -> object:
        """Resolve a credentials reference to an opaque handle.  The test bed needs no secret;
        a real client would fetch it from the vault here and keep it out of every return value."""
        return object()

    def run(self, ne: str, command: str, t_iso: str, *, credentials_ref: str = "") -> str:
        command = " ".join(command.split())
        if not ALLOWED_COMMAND.match(command):
            self._note(kind="refused", ne=ne, command=command, at=t_iso)
            raise CommandRefused(f"command not on the read-only allowlist: {command!r}")
        if not self.reachable(ne):
            self._note(kind="unreachable", ne=ne, command=command, at=t_iso)
            raise DeviceUnreachable(f"no management session to {ne}")
        self._resolve(credentials_ref)
        self._note(kind="command", ne=ne, command=command, at=t_iso, credentials_ref=credentials_ref)
        try:
            return self._shell.run(ne, command, t_iso)
        except self._err as e:
            return f"{e}\n"

    def controller_actions(self, ne: str, t_from: str, t_to: str, t_iso: str, *, credentials_ref: str = "") -> list[dict]:
        self._resolve(credentials_ref)
        self._note(kind="controller", ne=ne, command=f"actions {t_from}..{t_to}", at=t_iso, credentials_ref=credentials_ref)
        return self._ctrl.actions(ne, t_from, t_to, t_iso)

    def lake(self, store: str, t_iso: str, *, ne: str | None = None, t_from: str | None = None) -> list[dict]:
        self._note(kind="lake", store=store, ne=ne, at=t_iso)
        return self._lake.feed(store, t_iso, ne=ne, t_from=t_from)

    def access_log(self) -> list[dict]:
        return list(self._log)

    def close(self) -> None:
        for p in (self._shell, self._ctrl, self._lake):
            p.close()
