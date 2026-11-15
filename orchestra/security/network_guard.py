"""
OrchestraAI — Network Guard (EDR Network Defense)
==================================================
Real-time protection against ARP spoofing, rogue WiFi BSSIDs, and emergency isolation.
"""

import os
import re
import logging
import subprocess
from typing import Dict, Any, List, Optional, Set

logger = logging.getLogger("orchestra.security.network")

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_ARP_ROW_RE = re.compile(
    r"(\d{1,3}(?:\.\d{1,3}){3})\s+((?:[0-9a-fA-F]{2}[-:]){5}[0-9a-fA-F]{2})\s+(\w+)"
)


def run_hidden_cmd(cmd: List[str], timeout: int = 5, text: bool = True) -> subprocess.CompletedProcess:
    """Execute a local OS command without flashing a console window on Windows."""
    return subprocess.run(
        cmd,
        capture_output=True,
        text=text,
        timeout=timeout,
        creationflags=_CREATE_NO_WINDOW,
    )


class NetworkGuard:
    """Monitors local network interfaces, ARP tables, and WiFi BSSID integrity."""

    def __init__(self):
        self._trusted_bssids: Set[str] = set()
        self._last_gateway_mac: Optional[str] = None
        self._isolated = False

    def add_trusted_bssid(self, bssid: str):
        """Add a WiFi router hardware BSSID MAC to trusted whitelist."""
        clean = bssid.lower().replace("-", ":").strip()
        self._trusted_bssids.add(clean)
        logger.info(f"[Security] Trusted BSSID added: {clean}")

    def get_current_wifi(self) -> Dict[str, Any]:
        """Query current connected WiFi SSID and hardware BSSID using netsh."""
        try:
            res = run_hidden_cmd(["netsh", "wlan", "show", "interfaces"])
            if res.returncode != 0:
                return {"connected": False, "ssid": None, "bssid": None}

            out = res.stdout
            ssid_m = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.MULTILINE)
            bssid_m = re.search(r"^\s*BSSID\s*:\s*([0-9a-fA-F:-]+)", out, re.MULTILINE)
            state_m = re.search(r"^\s*State\s*:\s*(\w+)", out, re.MULTILINE)

            ssid = ssid_m.group(1).strip() if ssid_m else None
            bssid = bssid_m.group(1).strip().lower().replace("-", ":") if bssid_m else None
            state = state_m.group(1).strip().lower() if state_m else "disconnected"
            return {
                "connected": state == "connected",
                "ssid": ssid,
                "bssid": bssid,
                "is_trusted": (bssid in self._trusted_bssids) if bssid else False,
                "state": state,
            }
        except Exception as e:
            logger.error(f"[Security] Error querying WiFi interface: {e}")
            return {"connected": False, "error": str(e)}

    def parse_arp_table(self, custom_output: Optional[str] = None) -> List[Dict[str, str]]:
        """Parse the current ARP table into structured IP -> MAC mappings."""
        mappings: List[Dict[str, str]] = []
        try:
            output = custom_output if custom_output is not None else run_hidden_cmd(["arp", "-a"]).stdout
            for match in _ARP_ROW_RE.finditer(output):
                ip = match.group(1)
                mac = match.group(2).lower().replace("-", ":")
                if mac == "ff:ff:ff:ff:ff:ff" or ip.startswith(("224.", "239.")) or ip == "255.255.255.255":
                    continue
                mappings.append({"ip": ip, "mac": mac, "type": match.group(3).lower()})
        except Exception as e:
            logger.error(f"[Security] Error parsing ARP table: {e}")
        return mappings

    def check_arp_anomalies(self, arp_entries: Optional[List[Dict[str, str]]] = None) -> List[Dict[str, Any]]:
        """Detect ARP spoofing when multiple distinct IPs share the same MAC address."""
        entries = arp_entries if arp_entries is not None else self.parse_arp_table()
        mac_to_ips: Dict[str, List[str]] = {}
        for item in entries:
            mac_to_ips.setdefault(item["mac"], []).append(item["ip"])

        return [
            {
                "type": "arp_poisoning_suspected",
                "mac": mac,
                "conflicting_ips": ips,
                "description": (
                    f"Multiple IP addresses ({', '.join(ips)}) share the identical MAC address ({mac}). "
                    "Likely active Man-In-The-Middle attack."
                ),
            }
            for mac, ips in mac_to_ips.items()
            if len(ips) > 1
        ]

    def _toggle_network_state(self, isolate: bool) -> Dict[str, Any]:
        try:
            if isolate:
                logger.critical("[Security] EMERGENCY NETWORK ISOLATION TRIGGERED (Dual-Layer)!")
                fw_cmd = ["netsh", "advfirewall", "firewall", "add", "rule", "name=DARKI_EMERGENCY_ISOLATION", "dir=out", "action=block"]
                ps_cmd = "Disable-NetAdapter -Name '*' -Confirm:$false"
            else:
                fw_cmd = ["netsh", "advfirewall", "firewall", "delete", "rule", "name=DARKI_EMERGENCY_ISOLATION"]
                ps_cmd = "Enable-NetAdapter -Name '*' -Confirm:$false"

            run_hidden_cmd(fw_cmd)
            if os.name == "nt":
                run_hidden_cmd(["powershell", "-Command", ps_cmd])
            self._isolated = isolate
            if isolate:
                return {
                    "success": True,
                    "status": "network_isolated",
                    "message": "Dual-layer isolation active: Outbound firewall blocked & network adapters hardware-disabled.",
                }
            logger.info("[Security] Network isolation lifted. Adapters and connectivity restored.")
            return {
                "success": True,
                "status": "network_restored",
                "message": "Emergency isolation lifted. Network adapters re-enabled and connectivity restored.",
            }
        except Exception as e:
            label = "isolation" if isolate else "restore"
            logger.error(f"[Security] Network {label} failed: {e}")
            return {"success": False, "error": str(e)}

    def isolate_network(self) -> Dict[str, Any]:
        """Emergency dual-layer network kill-switch (firewall + adapter disable)."""
        return self._toggle_network_state(isolate=True)

    def restore_network(self) -> Dict[str, Any]:
        """Restore normal network traffic and re-enable network adapters."""
        return self._toggle_network_state(isolate=False)

    @property
    def is_isolated(self) -> bool:
        return self._isolated
