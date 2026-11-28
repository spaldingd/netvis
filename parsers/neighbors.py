"""
parsers/neighbors.py
Parses: show cdp neighbors detail / show lldp neighbors detail
"""
import re
from models.device import Neighbor, normalise_interface_name

_CDP_SEP_RE      = re.compile(r'^-{5,}', re.MULTILINE)
_CDP_DEVID_RE    = re.compile(r'^Device ID:\s*(.+)$', re.IGNORECASE)
_CDP_IP_RE       = re.compile(r'IP address:\s*(\S+)', re.IGNORECASE)
_CDP_PLATFORM_RE = re.compile(r'^Platform:\s*(.+?),', re.IGNORECASE)
_CDP_CAP_RE      = re.compile(r'Capabilities:\s*(.+)$', re.IGNORECASE)
_CDP_IFACE_RE    = re.compile(r'^Interface:\s*(\S+),\s*Port ID \(outgoing port\):\s*(\S+)', re.IGNORECASE)
_CDP_VERSION_RE  = re.compile(r'^Version\s*\s*:', re.IGNORECASE)

def parse_cdp(text: str) -> dict:
    results = {}
    if 'cdp neighbors detail' not in text.lower():
        return results
    section = _extract_section(text, 'cdp neighbors detail')
    if not section:
        return results
    for entry in _CDP_SEP_RE.split(section):
        lines = [l.rstrip() for l in entry.strip().splitlines() if l.strip()]
        if not lines:
            continue
        neighbor = Neighbor(protocol='cdp')
        local_port = None
        in_version = False
        version_lines = []
        for line in lines:
            m = _CDP_DEVID_RE.match(line)
            if m:
                neighbor.device_name = m.group(1).strip()
                in_version = False
                continue
            m = _CDP_IP_RE.search(line)
            if m and neighbor.ip_address is None:
                neighbor.ip_address = m.group(1)
                continue
            m = _CDP_PLATFORM_RE.match(line)
            if m:
                neighbor.platform = m.group(1).strip()
                mc = _CDP_CAP_RE.search(line)
                if mc:
                    neighbor.capabilities = mc.group(1).strip()
                continue
            m = _CDP_IFACE_RE.match(line)
            if m:
                local_port = normalise_interface_name(m.group(1))
                neighbor.remote_port = normalise_interface_name(m.group(2))
                continue
            if _CDP_VERSION_RE.match(line):
                in_version = True
                continue
            if in_version and line and not line.startswith(' '):
                version_lines.append(line.strip())
        if version_lines:
            neighbor.software_version = version_lines[0]
        if local_port and neighbor.device_name:
            results[local_port] = neighbor
    return results

def parse_lldp(text: str) -> dict:
    results = {}
    if 'lldp neighbors detail' not in text.lower():
        return results
    section = _extract_section(text, 'lldp neighbors detail')
    if not section:
        return results
    _LLDP_LOCAL_RE   = re.compile(r'^Local\s+Intf:\s*(\S+)', re.IGNORECASE)
    _LLDP_SYSNAME_RE = re.compile(r'^System Name:\s*(.+)$', re.IGNORECASE)
    _LLDP_PORT_RE    = re.compile(r'^Port id:\s*(\S+)', re.IGNORECASE)
    _LLDP_CAP_RE     = re.compile(r'^System Capabilities:\s*(.+)$', re.IGNORECASE)
    _LLDP_IP_RE      = re.compile(r'IP:\s*(\S+)', re.IGNORECASE)
    for entry in re.split(r'^-{5,}', section, flags=re.MULTILINE):
        lines = [l.rstrip() for l in entry.strip().splitlines() if l.strip()]
        if not lines:
            continue
        neighbor = Neighbor(protocol='lldp')
        local_port = None
        for line in lines:
            m = _LLDP_LOCAL_RE.match(line)
            if m:
                local_port = normalise_interface_name(m.group(1))
                continue
            m = _LLDP_SYSNAME_RE.match(line)
            if m:
                neighbor.device_name = m.group(1).strip()
                continue
            m = _LLDP_PORT_RE.match(line)
            if m:
                neighbor.remote_port = normalise_interface_name(m.group(1))
                continue
            m = _LLDP_CAP_RE.match(line)
            if m:
                neighbor.capabilities = m.group(1).strip()
                continue
            m = _LLDP_IP_RE.search(line)
            if m and neighbor.ip_address is None:
                neighbor.ip_address = m.group(1)
                continue
        if local_port and (neighbor.device_name or neighbor.ip_address):
            results[local_port] = neighbor
    return results

def _extract_section(text: str, keyword: str) -> str:
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if keyword in line.lower():
            start = i + 1
            break
    if start is None:
        return ''
    collected = []
    for line in lines[start:]:
        if line.startswith('#'):
            break
        collected.append(line)
    return '\n'.join(collected)
