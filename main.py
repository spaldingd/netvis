#!/usr/bin/env python3
"""
main.py
Entry point for the Cisco device visualisation tool.

Usage:
    # Default: all formats, all files in sample_data/
    python3 main.py

    # Specific file(s)
    python3 main.py switch1.txt
    python3 main.py switch1.txt switch2.txt

    # Choose output format(s)
    python3 main.py --format table      switch1.txt   # original table layout (Graphviz)
    python3 main.py --format mindmap    switch1.txt   # radial mindmap (Graphviz twopi)
    python3 main.py --format mermaid    switch1.txt   # Mermaid mindmap (.md + .html)
    python3 main.py --format cytoscape  switch1.txt           # interactive HTML (no install)
    python3 main.py --format topology   switch1.txt switch2.txt  # multi-device topology
    python3 main.py --format all        switch1.txt switch2.txt  # all formats (default)

    # Hide unused / unconfigured ports
    python3 main.py --hide-unused switch1.txt          # drop notconnect + no config
    python3 main.py --hide-unused=notconnect switch1.txt  # only drop link-down ports
    python3 main.py --hide-unused=unconfigured switch1.txt  # only drop vlan1/no-desc ports
    python3 main.py --hide-unused=disabled switch1.txt    # only drop admin shutdown ports

    # Combine flags freely
    python3 main.py --format mermaid --hide-unused switch1.txt

    # Custom output directory
    python3 main.py --output diagrams --format mermaid switch1.txt

Output files per device:
    table      ->  <hostname>.dot / .png / .svg
    mindmap    ->  <hostname>_mindmap.dot / .png / .svg
    mermaid    ->  <hostname>_mindmap.md / .html
    cytoscape  ->  <hostname>_cytoscape.html
    topology   ->  topology_cytoscape.html  (one file covering all devices)
    JSON data model always written regardless of format:
                   <hostname>.json
"""

import sys
import os
import glob
import argparse
import copy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from merger import merge_device
from models.device import PortStatus


FORMATS     = ('table', 'mindmap', 'mermaid', 'cytoscape', 'topology', 'all')
FORMAT_HELP = (
    'table      : original port-table diagram  (Graphviz dot layout)\n'
    'mindmap    : radial mindmap diagram       (Graphviz twopi layout)\n'
    'mermaid    : Mermaid mindmap              (.md + standalone .html)\n'
    'cytoscape  : interactive per-device graph (standalone .html)\n'
    'topology   : interactive multi-device map (standalone .html)\n'
    'all        : all five formats             (default)\n'
)

# What each --hide-unused value actually removes
HIDE_HELP = (
    'all          : hide notconnect + disabled + unconfigured ports (default when flag given)\n'
    'notconnect   : hide ports whose link is down but are not admin-shutdown\n'
    'disabled     : hide ports that are administratively shut down\n'
    'unconfigured : hide ports still on default config (vlan 1, no description, no neighbour)\n'
)


def _is_notconnect(iface) -> bool:
    """Link is down and port is not admin-shutdown."""
    return (
        iface.status in (PortStatus.NOT_CONNECTED, 'notconnect')
        and not iface.admin_shutdown
    )


def _is_disabled(iface) -> bool:
    """Port is administratively shut down."""
    return iface.admin_shutdown or iface.status in (PortStatus.DISABLED, 'disabled')


def _is_unconfigured(iface) -> bool:
    """
    Port appears to have no meaningful config applied:
      - No description
      - No neighbour discovered
      - Access VLAN is 1 (or unset) with no explicit config indicators
      - Not a trunk, not routed, not a port-channel member
    A port matching all of these is almost certainly an unused default port.
    """
    from models.device import PortMode
    has_desc     = bool(iface.description)
    has_neighbor = iface.neighbor is not None
    has_vlan     = iface.access_vlan not in (None, 1)
    is_trunk     = iface.mode in (PortMode.TRUNK, 'trunk')
    is_routed    = iface.mode in (PortMode.ROUTED, 'routed')
    is_lag_mbr   = iface.mode == PortMode.PORTCHANNEL_MEMBER
    has_vrf      = bool(iface.vrf)

    return not any([has_desc, has_neighbor, has_vlan, is_trunk, is_routed, is_lag_mbr, has_vrf])


def filter_device(device, hide: str):
    """
    Return a shallow-copied Device with unwanted interfaces removed.
    The original device object is not mutated.
    `hide` is one of: 'all', 'notconnect', 'disabled', 'unconfigured'
    """
    filtered = copy.copy(device)
    filtered.interfaces = {}

    removed = []
    for name, iface in device.interfaces.items():
        # Never filter SVIs or loopbacks — they carry meaningful config
        if not iface.is_physical():
            filtered.interfaces[name] = iface
            continue

        drop = False
        if hide in ('all', 'notconnect')   and _is_notconnect(iface):
            drop = True
        if hide in ('all', 'disabled')     and _is_disabled(iface):
            drop = True
        if hide in ('all', 'unconfigured') and _is_unconfigured(iface):
            drop = True

        if drop:
            removed.append(name)
        else:
            filtered.interfaces[name] = iface

    return filtered, removed


def process_file(filepath: str, output_dir: str, formats: set, hide: str):
    """Parse one device file, run per-device renderers, return the Device object."""
    print(f'\n[->] Processing: {filepath}')

    try:
        with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
            text = f.read()
    except OSError as e:
        print(f'  [ERROR] Could not read file: {e}')
        return None

    try:
        device = merge_device(text, source_file=filepath)
    except Exception as e:
        print(f'  [ERROR] Parsing failed: {e}')
        import traceback; traceback.print_exc()
        return None

    physical   = device.physical_interfaces()
    nb_count   = sum(1 for i in device.interfaces.values() if i.neighbor)
    connected  = sum(1 for i in physical if i.status == 'connected')

    print(f'  hostname  : {device.hostname}')
    print(f'  interfaces: {len(device.interfaces)} total ({len(physical)} physical, {connected} connected)')
    print(f'  neighbours: {nb_count}')

    # Apply port filter if requested
    if hide:
        device, removed = filter_device(device, hide)
        if removed:
            print(f'  [filter]  : --hide-unused={hide} removed {len(removed)} port(s): '
                  f'{", ".join(sorted(removed))}')

    # Always save JSON data model
    import json, os as _os
    _os.makedirs(output_dir, exist_ok=True)
    json_path = _os.path.join(output_dir, f'{device.hostname}.json')
    with open(json_path, 'w', encoding='utf-8') as f:
        f.write(device.to_json())
    print(f'  [ok] JSON    -> {json_path}')

    # --- Table renderer (original) ---
    if 'table' in formats:
        try:
            from renderers.graphviz_renderer import render as render_table
            paths = render_table(device, output_dir)
            _report_paths('TABLE', paths)
        except Exception as e:
            print(f'  [ERROR] Table render failed: {e}')
            import traceback; traceback.print_exc()

    # --- Mindmap renderer (Graphviz twopi) ---
    if 'mindmap' in formats:
        try:
            from renderers.graphviz_mindmap_renderer import render as render_mindmap
            paths = render_mindmap(device, output_dir)
            _report_paths('MMAP ', paths)
        except Exception as e:
            print(f'  [ERROR] Mindmap render failed: {e}')
            import traceback; traceback.print_exc()

    # --- Mermaid renderer ---
    if 'mermaid' in formats:
        try:
            from renderers.mermaid_renderer import render as render_mermaid
            paths = render_mermaid(device, output_dir)
            _report_paths('MMD  ', paths)
        except Exception as e:
            print(f'  [ERROR] Mermaid render failed: {e}')
            import traceback; traceback.print_exc()

    # --- Cytoscape renderer ---
    if 'cytoscape' in formats:
        try:
            from renderers.cytoscape_renderer import render as render_cytoscape
            paths = render_cytoscape(device, output_dir)
            _report_paths('CYT  ', paths)
        except Exception as e:
            print(f'  [ERROR] Cytoscape render failed: {e}')
            import traceback; traceback.print_exc()

    return device   # returned to main() for topology renderer


def _report_paths(tag: str, paths: dict) -> None:
    for fmt, path in paths.items():
        if os.path.exists(path):
            size = os.path.getsize(path)
            print(f'  [ok] {tag} {fmt.upper():<4} -> {path}  ({size:,} bytes)')
        else:
            print(f'  [!]  {tag} {fmt.upper():<4} -> not generated: {path}')


def main():
    parser = argparse.ArgumentParser(
        description='Parse Cisco show-command output and generate device diagrams.',
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        'files', nargs='*',
        help='Input .txt files (one per device). Defaults to sample_data/*.txt'
    )
    parser.add_argument(
        '--output', '-o', default='output',
        help='Output directory (default: ./output)'
    )
    parser.add_argument(
        '--format', '-f', default='all', choices=FORMATS,
        metavar='FORMAT',
        help=f'Output format. Choices:\n{FORMAT_HELP}'
    )
    parser.add_argument(
        '--hide-unused', action='store_true', default=False,
        dest='hide_unused',
        help='Remove unused/unconfigured ports from all output (combines all hide modes).'
    )
    parser.add_argument(
        '--hide-mode',
        choices=('all', 'notconnect', 'disabled', 'unconfigured'),
        default='all',
        dest='hide_mode',
        metavar='MODE',
        help=(
            'Which ports to hide when --hide-unused is set (default: all).\n'
            f'{HIDE_HELP}'
        )
    )
    args = parser.parse_args()

    # Resolve which renderers to run
    if args.format == 'all':
        formats = {'table', 'mindmap', 'mermaid', 'cytoscape', 'topology'}
    else:
        formats = {args.format}

    # None means no filtering; otherwise use the chosen mode
    hide = args.hide_mode if args.hide_unused else None

    # Resolve file list
    if args.files:
        files = []
        for pattern in args.files:
            expanded = glob.glob(pattern)
            files.extend(expanded if expanded else [pattern])
    else:
        default_dir = os.path.join(os.path.dirname(__file__), 'sample_data')
        files = sorted(glob.glob(os.path.join(default_dir, '*.txt')))
        if not files:
            print(f'No .txt files found in {default_dir}')
            sys.exit(1)

    print(f'Output directory : {args.output}')
    print(f'Format(s)        : {", ".join(sorted(formats))}')
    print(f'Hide unused      : {hide or "no (showing all ports)"}')
    print(f'Files to process : {len(files)}')

    # Per-device pass — collect parsed Device objects for topology renderer
    parsed_devices = []
    for filepath in files:
        device = process_file(filepath, args.output, formats, hide)
        if device is not None:
            parsed_devices.append(device)

    # Topology renderer — runs once across all parsed devices
    if 'topology' in formats and len(parsed_devices) > 0:
        print(f'\n[->] Building topology across {len(parsed_devices)} device(s)...')
        try:
            from renderers.cytoscape_topology_renderer import render as render_topology
            paths = render_topology(parsed_devices, args.output, filename='topology')
            for fmt, path in paths.items():
                if os.path.exists(path):
                    size = os.path.getsize(path)
                    print(f'  [ok] TOPO  {fmt.upper():<4} -> {path}  ({size:,} bytes)')
                else:
                    print(f'  [!]  TOPO  {fmt.upper():<4} -> not generated: {path}')
        except Exception as e:
            print(f'  [ERROR] Topology render failed: {e}')
            import traceback; traceback.print_exc()

    print('\n[ok] Done.')


if __name__ == '__main__':
    main()
