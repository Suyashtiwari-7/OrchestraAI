"""
OrchestraAI — Active Intruder & Threat Containment Guard
=========================================================
Detects unauthorized RDP sessions, rogue attack binaries, and executes lock/kickout response.
"""

import os
import logging
from typing import Dict, Any, List, Optional

from .network_guard import run_hidden_cmd

logger = logging.getLogger("orchestra.security.intruder")

SUSPICIOUS_PROCESS_NAMES = {
    "mimikatz.exe", "mimikatz",
    "nc.exe", "ncat.exe", "netcat.exe",
    "meterpreter",
    "chisel.exe",
    "psexec.exe", "psexesvc.exe",
    "cain.exe",
    "pwdump.exe",
    "procdump.exe",
}


class IntruderGuard:
    """Detects unauthorized remote sessions and executes automated incident response containment."""

    def __init__(self):
        self._authorized_users: set = set()
        current_user = os.getenv("USERNAME", "").lower()
        if current_user:
            self._authorized_users.add(current_user)

    def scan_active_sessions(self, custom_output: Optional[str] = None) -> List[Dict[str, Any]]:
        """Scan active Windows user sessions using qwinsta for remote RDP sessions."""
        sessions: List[Dict[str, Any]] = []
        try:
            output = custom_output if custom_output is not None else run_hidden_cmd(["qwinsta"]).stdout
            for line in output.strip().split("\n")[1:]:
                parts = line.split()
                if not parts:
                    continue
                session_name = parts[0].replace(">", "").strip()
                state = "Active" if "Active" in line or "Disc" in line else "Listen"
                session_id = next((int(tok) for tok in parts if tok.isdigit()), None)
                is_rdp = "rdp" in session_name.lower() or "tcp" in session_name.lower()

                if session_id is not None and state == "Active" and is_rdp:
                    sessions.append({
                        "session_name": session_name,
                        "session_id": session_id,
                        "state": state,
                        "is_remote": True,
                        "suspicious": True,
                        "description": f"Active Remote Desktop (RDP) session detected on Session ID {session_id} ({session_name}).",
                    })
        except Exception as e:
            logger.debug(f"[Security] qwinsta session query failed: {e}")
        return sessions

    def scan_suspicious_processes(self) -> List[Dict[str, Any]]:
        """Scan running processes for known attack tool binaries."""
        threats: List[Dict[str, Any]] = []
        try:
            import psutil
            for proc in psutil.process_iter(["pid", "name", "cmdline", "username"]):
                try:
                    name = proc.info.get("name") or ""
                    if name.lower() not in SUSPICIOUS_PROCESS_NAMES:
                        continue
                    pid = proc.info.get("pid")
                    cmdline = " ".join(proc.info.get("cmdline") or [])
                    threats.append({
                        "type": "suspicious_process",
                        "name": name,
                        "pid": pid,
                        "cmdline": cmdline[:200],
                        "severity": "CRITICAL",
                        "description": f"Known attack tool executable detected: {name} (PID: {pid}).",
                    })
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
        except ImportError:
            logger.debug("psutil not available for process scanning.")
        except Exception as e:
            logger.error(f"[Security] Process scan error: {e}")
        return threats

    def execute_kickout(self, session_id: Optional[int] = None, pid: Optional[int] = None) -> Dict[str, Any]:
        """Forcibly terminate target process, logoff session, and lock workstation."""
        logger.critical(f"[Security] INITIATING INCIDENT RESPONSE: KICK OUT INTRUDER (Session={session_id}, PID={pid})")
        results: List[str] = []

        if pid:
            try:
                run_hidden_cmd(["taskkill", "/F", "/T", "/PID", str(pid)], text=False)
                results.append(f"Process PID {pid} killed.")
            except Exception as e:
                results.append(f"Process kill error: {e}")

        if session_id is not None:
            try:
                run_hidden_cmd(["logoff", str(session_id)], text=False)
                results.append(f"Session {session_id} logged off.")
            except Exception as e:
                results.append(f"Session logoff error: {e}")

        self.lock_workstation()
        results.append("Workstation locked.")
        return {"success": True, "action": "kickout_executed", "details": " | ".join(results)}

    def lock_workstation(self) -> bool:
        """Immediately lock the Windows workstation."""
        try:
            if os.name == "nt":
                run_hidden_cmd(["rundll32.exe", "user32.dll,LockWorkStation"], text=False)
                logger.info("[Security] Workstation successfully locked.")
                return True
        except Exception as e:
            logger.error(f"[Security] Failed to lock workstation: {e}")
        return False
