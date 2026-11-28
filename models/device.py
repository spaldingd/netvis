"""
models/device.py
Core data model for a parsed Cisco device.
All fields except interface name are Optional to handle incomplete data gracefully.
"""

from __future__ import annotations
from dataclasses import dataclass, field, asdict
from typing import Optional
import json


class PortMode:
    ACCESS = "access"
    TRUNK = "trunk"
    ROUTED = "routed"
    PORTCHANNEL_MEMBER = "portchannel_member"
    UNKNOWN = "unknown"


class PortStatus:
    CONNECTED = "connected"
    NOT_CONNECTED = "notconnect"
    DISABLED = "disabled"
    ERR_DISABLED = "err-disabled"
    UNKNOWN = "unknown"


@dataclass
class Neighbor:
    protocol: str
    device_name: Optional[str] = None
    remote_port: Optional[str] = None
    platform: Optional[str] = None
    ip_address: Optional[str] = None
    software_version: Optional[str] = None
    capabilities: Optional[str] = None


@dataclass
class Interface:
    name: str
    description: Optional[str] = None
    status: Optional[str] = None
    admin_shutdown: bool = False
    mac_address: Optional[str] = None
    speed: Optional[str] = None
    duplex: Optional[str] = None
    media_type: Optional[str] = None
    mtu: Optional[int] = None
    bandwidth_kbit: Optional[int] = None
    mode: Optional[str] = None
    access_vlan: Optional[int] = None
    allowed_vlans: list = field(default_factory=list)
    voice_vlan: Optional[int] = None
    native_vlan: Optional[int] = None
    portchannel_group: Optional[str] = None
    spanning_tree_portfast: bool = False
    ip_address: Optional[str] = None
    ip_mask: Optional[str] = None
    vrf: Optional[str] = None
    neighbor: Optional[Neighbor] = None
    raw_allowed_vlans: Optional[str] = None

    # Sub-interface fields (populated during merge for dot-notation interfaces)
    parent_interface: Optional[str] = None   # e.g. 'Gi0/1' for 'Gi0/1.10'
    subif_id: Optional[str] = None           # e.g. '10' for 'Gi0/1.10'
    encapsulation_dot1q: Optional[int] = None  # VLAN tag from encapsulation dot1Q

    def is_physical(self) -> bool:
        n = self.name.lower()
        return not (n.startswith("vlan") or n.startswith("vl") or
                    n.startswith("loopback") or n.startswith("lo"))

    def is_subinterface(self) -> bool:
        """Return True if this is a sub-interface (contains a dot after the port number)."""
        import re
        return bool(re.search(r'\d+\.\d+$', self.name))

    def short_name(self) -> str:
        replacements = [
            ("GigabitEthernet", "Gi"), ("FastEthernet", "Fa"),
            ("TenGigabitEthernet", "Te"), ("TwentyFiveGigE", "Twe"),
            ("FortyGigabitEthernet", "Fo"), ("HundredGigE", "Hu"),
            ("Port-channel", "Po"), ("Ethernet", "Et"),
            ("Vlan", "Vl"), ("Loopback", "Lo"),
        ]
        name = self.name
        for long, short in replacements:
            if name.startswith(long):
                return short + name[len(long):]
        return name


@dataclass
class Device:
    hostname: str
    source_file: str
    interfaces: dict = field(default_factory=dict)
    platform: Optional[str] = None
    ios_version: Optional[str] = None

    def physical_interfaces(self) -> list:
        """Physical interfaces excluding sub-interfaces and SVIs."""
        return sorted(
            [i for i in self.interfaces.values()
             if i.is_physical() and not i.is_subinterface()],
            key=lambda i: _interface_sort_key(i.name)
        )

    def svi_interfaces(self) -> list:
        return [i for i in self.interfaces.values() if not i.is_physical()]

    def subinterfaces(self) -> list:
        """All sub-interfaces (dot-notation), sorted by parent then sub-id."""
        return sorted(
            [i for i in self.interfaces.values() if i.is_subinterface()],
            key=lambda i: _interface_sort_key(i.name)
        )

    def subinterfaces_of(self, parent_name: str) -> list:
        """Return sub-interfaces whose parent is parent_name."""
        return sorted(
            [i for i in self.interfaces.values()
             if i.is_subinterface() and i.parent_interface == parent_name],
            key=lambda i: _interface_sort_key(i.name)
        )

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=str)


def _interface_sort_key(name: str):
    import re
    parts = re.split(r'(\d+)', name)
    key = []
    for p in parts:
        try:
            key.append(int(p))
        except ValueError:
            key.append(p.lower())
    return key


def normalise_interface_name(name: str) -> str:
    import re
    name = name.strip()
    name = re.sub(r'(\D)\s+(\d)', r'\1\2', name)
    mappings = [
        (r'^(?:GigabitEthernet|Gig|GE)', 'Gi'),
        (r'^(?:FastEthernet|Fas)', 'Fa'),
        (r'^(?:TenGigabitEthernet|TenGig|TGE|Te)', 'Te'),
        (r'^(?:TwentyFiveGigE|Twe)', 'Twe'),
        (r'^(?:FortyGigabitEthernet|Fo)', 'Fo'),
        (r'^(?:HundredGigE|Hu)', 'Hu'),
        (r'^(?:Port-channel|Port-Channel|po)', 'Po'),
        (r'^(?:Ethernet|Eth)', 'Et'),
        (r'^(?:Vlan|VLAN|vlan)', 'Vl'),
        (r'^(?:Loopback|Loop)', 'Lo'),
    ]
    import re as _re
    for pattern, replacement in mappings:
        m = _re.match(pattern, name, _re.IGNORECASE)
        if m:
            return replacement + name[m.end():]
    return name
