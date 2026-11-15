"""
OrchestraAI — Unified Security Manager (Autonomous EDR & IR Coordinator)
========================================================================
Coordinates NetworkGuard, BadUSBGuard, and IntruderGuard with alert cooldowns.
"""

import time
import logging
import threading
from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, Any, List, Optional, Callable

from .network_guard import NetworkGuard
from .badusb_guard import BadUSBGuard
from .intruder_guard import IntruderGuard

logger = logging.getLogger("orchestra.security.manager")


class ThreatLevel(Enum):
    INFO = "INFO"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


@dataclass
class SecurityIncident:
    """Represents a detected security incident."""
    title: str
    threat_level: ThreatLevel
    description: str
    source_guard: str
    action_taken: str = "logged"
    timestamp: float = field(default_factory=time.time)


class SecurityManager:
    """Central orchestrator for DARKI's autonomous EDR & Incident Response subsystem."""

    AUDIT_INTERVAL = 10.0
    ALERT_COOLDOWN = 120.0
    MAX_INCIDENTS = 200

    def __init__(
        self,
        on_incident: Optional[Callable[[SecurityIncident], None]] = None,
        on_voice_alert: Optional[Callable[[str], None]] = None,
    ):
        self.network = NetworkGuard()
        self.badusb = BadUSBGuard()
        self.intruder = IntruderGuard()

        self.on_incident = on_incident
        self.on_voice_alert = on_voice_alert

        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._incidents: List[SecurityIncident] = []
        self._last_alert_times: Dict[str, float] = {}
        self._lock = threading.Lock()

    def start(self):
        """Start the background autonomous security monitor."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True, name="SecurityManagerThread")
        self._thread.start()
        logger.info("[*] Autonomous Security Manager (EDR) started.")

    def stop(self):
        """Stop the security monitor."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        logger.info("[*] Security Manager stopped.")

    def _record_threat(
        self,
        dedup_key: str,
        title: str,
        threat_level: ThreatLevel,
        description: str,
        source_guard: str,
        action_taken: str,
        spoken_alert: Optional[str],
        cooldown: Optional[float] = None,
    ):
        now = time.time()
        cd = self.ALERT_COOLDOWN if cooldown is None else cooldown
        with self._lock:
            if cd > 0 and (now - self._last_alert_times.get(dedup_key, 0.0)) < cd:
                return
            self._last_alert_times[dedup_key] = now
            incident = SecurityIncident(
                title=title,
                threat_level=threat_level,
                description=description,
                source_guard=source_guard,
                action_taken=action_taken,
            )
            self._incidents.append(incident)
            if len(self._incidents) > self.MAX_INCIDENTS:
                del self._incidents[:-self.MAX_INCIDENTS]

        logger.critical(f"[SECURITY INCIDENT] [{incident.threat_level.value}] {incident.title}: {incident.description}")
        for cb, arg, label in ((self.on_incident, incident, "Incident"), (self.on_voice_alert, spoken_alert, "Voice alert")):
            if cb and arg:
                try:
                    cb(arg)
                except Exception as e:
                    logger.error(f"[Security] {label} callback error: {e}")

    def _monitor_loop(self):
        """Background loop: checks ARP anomalies, active RDP sessions, and suspicious processes."""
        while self._running:
            try:
                for threat in self.network.check_arp_anomalies():
                    self._record_threat(
                        f"arp:{threat['mac']}",
                        "ARP Cache Poisoning Detected (MITM Attack)",
                        ThreatLevel.HIGH,
                        threat["description"],
                        "NetworkGuard",
                        "warn_user",
                        "Security Warning: Active ARP Poisoning attack detected on local network!",
                    )
                for sess in self.intruder.scan_active_sessions():
                    if sess.get("suspicious"):
                        self._record_threat(
                            f"rdp:{sess['session_id']}",
                            "Unauthorized Remote Session Detected",
                            ThreatLevel.CRITICAL,
                            sess["description"],
                            "IntruderGuard",
                            "containment_ready",
                            "Security Alert: Active remote desktop session detected!",
                        )
                for p_threat in self.intruder.scan_suspicious_processes():
                    self._record_threat(
                        f"proc:{p_threat.get('pid')}:{p_threat['name']}",
                        f"Malicious Binary Detected: {p_threat['name']}",
                        ThreatLevel.CRITICAL,
                        p_threat["description"],
                        "IntruderGuard",
                        "kill_ready",
                        f"Critical Security Alert: Suspicious attack tool {p_threat['name']} detected!",
                    )
            except Exception as e:
                logger.error(f"[Security] Monitor loop tick error: {e}")

            time.sleep(self.AUDIT_INTERVAL)

    def _dispatch_incident(self, incident: SecurityIncident, spoken_alert: Optional[str] = None):
        """Compatibility helper for direct incident dispatch."""
        self._record_threat(
            f"direct:{incident.source_guard}:{incident.title}",
            incident.title,
            incident.threat_level,
            incident.description,
            incident.source_guard,
            incident.action_taken,
            spoken_alert,
            cooldown=0,
        )

    def run_full_audit(self) -> Dict[str, Any]:
        """Execute an on-demand comprehensive security audit of the endpoint."""
        wifi_info = self.network.get_current_wifi()
        arp_threats = self.network.check_arp_anomalies()
        sessions = self.intruder.scan_active_sessions()
        proc_threats = self.intruder.scan_suspicious_processes()
        has_threats = bool(arp_threats or sessions or proc_threats)
        return {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "status": "THREATS_DETECTED" if has_threats else "SECURE",
            "wifi": wifi_info,
            "arp_threats_count": len(arp_threats),
            "arp_threats": arp_threats,
            "remote_sessions_count": len(sessions),
            "remote_sessions": sessions,
            "suspicious_processes_count": len(proc_threats),
            "suspicious_processes": proc_threats,
            "network_isolated": self.network.is_isolated,
            "total_incidents_recorded": len(self._incidents),
        }

    def handle_keystroke(self, char: str) -> Dict[str, Any]:
        """Feed typed character into BadUSB analysis engine and lock on attack."""
        result = self.badusb.record_keystroke(char)
        if result.get("is_attack"):
            self.intruder.lock_workstation()
            self._record_threat(
                f"badusb:{result.get('type')}",
                f"BadUSB Hardware Attack Detected ({result.get('type')})",
                ThreatLevel.CRITICAL,
                result.get("description", "BadUSB keystroke injection detected."),
                "BadUSBGuard",
                "lock_workstation",
                "BadUSB Attack Detected! Workstation locked.",
                cooldown=0,
            )
        return result

    def get_incidents(self) -> List[Dict[str, Any]]:
        """Return list of recorded security incidents."""
        with self._lock:
            return [
                {
                    "title": inc.title,
                    "threat_level": inc.threat_level.value,
                    "description": inc.description,
                    "source_guard": inc.source_guard,
                    "action_taken": inc.action_taken,
                    "timestamp": inc.timestamp,
                }
                for inc in self._incidents
            ]
