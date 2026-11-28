"""
merger.py
Combines parser outputs into a single Device model.
"""
from models.device import Device, Interface, normalise_interface_name
import parsers.interfaces_status as p_status
import parsers.interfaces_detail as p_detail
import parsers.running_config as p_config
import parsers.neighbors as p_neighbors


def merge_device(text: str, source_file: str) -> Device:
    status_ifaces           = p_status.parse(text)
    detail_ifaces           = p_detail.parse(text)
    hostname, config_ifaces = p_config.parse(text)
    cdp_neighbors           = p_neighbors.parse_cdp(text)
    lldp_neighbors          = p_neighbors.parse_lldp(text)

    if not hostname:
        import os
        hostname = os.path.splitext(os.path.basename(source_file))[0]

    device = Device(hostname=hostname, source_file=source_file)
    all_names = set(status_ifaces) | set(detail_ifaces) | set(config_ifaces)

    for name in all_names:
        iface = Interface(name=name)
        _apply(iface, status_ifaces.get(name))
        _apply(iface, detail_ifaces.get(name))
        _apply(iface, config_ifaces.get(name))
        if name in lldp_neighbors:
            iface.neighbor = lldp_neighbors[name]
        if name in cdp_neighbors:
            iface.neighbor = cdp_neighbors[name]
        device.interfaces[name] = iface

    for iface in device.interfaces.values():
        if iface.portchannel_group:
            po_name = normalise_interface_name(f'Po{iface.portchannel_group}')
            if po_name not in device.interfaces:
                device.interfaces[po_name] = Interface(name=po_name)

    # Derive parent_interface and subif_id for sub-interfaces
    # e.g. 'Gi0/1.10' -> parent='Gi0/1', subif_id='10'
    import re as _re
    for iface in device.interfaces.values():
        if iface.is_subinterface():
            m = _re.match(r'^(.+)\.(\d+)$', iface.name)
            if m:
                iface.parent_interface = m.group(1)
                iface.subif_id = m.group(2)

    return device


def _apply(target: Interface, source: Interface):
    if source is None:
        return
    skip = {'name'}
    for field_name, value in source.__dict__.items():
        if field_name in skip:
            continue
        if value is None:
            continue
        if isinstance(value, bool) and not value:
            continue
        if isinstance(value, list) and not value:
            continue
        existing = getattr(target, field_name, None)
        if existing is None or existing == [] or existing is False:
            setattr(target, field_name, value)
