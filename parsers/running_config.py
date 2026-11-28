"""
parsers/running_config.py
Parses: show running-config
"""
import re
from models.device import Interface, PortMode, normalise_interface_name

_HOSTNAME_RE    = re.compile(r'^hostname\s+(\S+)', re.IGNORECASE)
_IFACE_RE       = re.compile(r'^interface\s+(\S+)', re.IGNORECASE)
_DESC_RE        = re.compile(r'^\s+description\s+(.+)$')
_MODE_RE        = re.compile(r'^\s+switchport mode\s+(\S+)', re.IGNORECASE)
_ACCESS_VLAN_RE = re.compile(r'^\s+switchport access vlan\s+(\d+)', re.IGNORECASE)
_TRUNK_VLANS_RE = re.compile(r'^\s+switchport trunk allowed vlan\s+(.+)$', re.IGNORECASE)
_TRUNK_NATIVE_RE= re.compile(r'^\s+switchport trunk native vlan\s+(\d+)', re.IGNORECASE)
_VOICE_VLAN_RE  = re.compile(r'^\s+switchport voice vlan\s+(\d+)', re.IGNORECASE)
_VRF_RE         = re.compile(r'^\s+ip vrf forwarding\s+(\S+)', re.IGNORECASE)
_IP_RE          = re.compile(r'^\s+ip address\s+(\S+)\s+(\S+)', re.IGNORECASE)
_CHANNEL_RE     = re.compile(r'^\s+channel-group\s+(\d+)', re.IGNORECASE)
_PORTFAST_RE    = re.compile(r'^\s+spanning-tree portfast', re.IGNORECASE)
_SHUTDOWN_RE    = re.compile(r'^\s+shutdown\b', re.IGNORECASE)
_ENCAP_DOT1Q_RE = re.compile(r'^\s+encapsulation dot1Q\s+(\d+)', re.IGNORECASE)

def parse(text: str):
    hostname = None
    results = {}
    current_name = None
    current_iface = None
    in_config = False

    def flush():
        if current_name and current_iface:
            results[current_name] = current_iface

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if line.startswith('#'):
            if 'running-config' in line.lower() or 'running config' in line.lower():
                in_config = True
            else:
                flush()
                if in_config:
                    in_config = False
                    current_name = None
                    current_iface = None
            continue
        if not in_config:
            continue
        m = _HOSTNAME_RE.match(line)
        if m:
            hostname = m.group(1)
            continue
        m = _IFACE_RE.match(line)
        if m:
            flush()
            current_name = normalise_interface_name(m.group(1))
            current_iface = Interface(name=current_name)
            continue
        if current_iface is None:
            continue
        m = _DESC_RE.match(line)
        if m:
            current_iface.description = m.group(1).strip()
            continue
        if _SHUTDOWN_RE.match(line):
            current_iface.admin_shutdown = True
            continue
        m = _MODE_RE.match(line)
        if m:
            mode_str = m.group(1).lower()
            current_iface.mode = PortMode.ACCESS if mode_str == 'access' else PortMode.TRUNK if mode_str == 'trunk' else mode_str
            continue
        m = _ACCESS_VLAN_RE.match(line)
        if m:
            current_iface.access_vlan = int(m.group(1))
            continue
        m = _TRUNK_VLANS_RE.match(line)
        if m:
            raw = m.group(1).strip()
            current_iface.raw_allowed_vlans = raw
            current_iface.allowed_vlans = _expand_vlan_range(raw)
            continue
        m = _TRUNK_NATIVE_RE.match(line)
        if m:
            current_iface.native_vlan = int(m.group(1))
            continue
        m = _VOICE_VLAN_RE.match(line)
        if m:
            current_iface.voice_vlan = int(m.group(1))
            continue
        m = _VRF_RE.match(line)
        if m:
            current_iface.vrf = m.group(1)
            continue
        m = _IP_RE.match(line)
        if m:
            current_iface.ip_address = m.group(1)
            current_iface.ip_mask = m.group(2)
            if current_iface.mode is None:
                current_iface.mode = PortMode.ROUTED
            continue
        m = _CHANNEL_RE.match(line)
        if m:
            current_iface.portchannel_group = m.group(1)
            current_iface.mode = PortMode.PORTCHANNEL_MEMBER
            continue
        if _PORTFAST_RE.match(line):
            current_iface.spanning_tree_portfast = True
            continue
        m = _ENCAP_DOT1Q_RE.match(line)
        if m:
            current_iface.encapsulation_dot1q = int(m.group(1))
            # Sub-interfaces are routed by nature when they have an encapsulation
            if current_iface.mode is None:
                current_iface.mode = PortMode.ROUTED
            continue
    flush()
    return hostname, results

def _expand_vlan_range(vlan_str: str) -> list:
    vlans = []
    for part in vlan_str.split(','):
        part = part.strip()
        if '-' in part:
            try:
                start, end = part.split('-', 1)
                vlans.extend(range(int(start), int(end) + 1))
            except ValueError:
                vlans.append(part)
        elif part.isdigit():
            vlans.append(int(part))
        elif part:
            vlans.append(part)
    return sorted(set(vlans), key=lambda x: (isinstance(x, str), x))
