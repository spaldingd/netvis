# netvis

A Python CLI tool that parses Cisco IOS/IOS-XE show-command output files and generates interactive visual diagrams of device configuration and network topology. No network access required at run time — it works entirely from text files you collect manually or via a separate script.

---

## Contents

- [What it does](#what-it-does)
- [Requirements](#requirements)
- [Installation](#installation)
- [Collecting input data](#collecting-input-data)
- [Usage](#usage)
- [Output formats](#output-formats)
- [Options reference](#options-reference)
- [Project structure](#project-structure)
- [How it works](#how-it-works)
- [Known limitations and caveats](#known-limitations-and-caveats)
- [Suggested next steps](#suggested-next-steps)

---

## What it does

Given one plain-text file per device containing the output of standard Cisco show commands, netvis:

- Parses all interface configuration — mode (access/trunk/routed), VLANs, VRFs, IP addresses, sub-interfaces, port-channels, descriptions, and physical state
- Discovers connected devices from CDP and LLDP neighbour output
- Merges all parsed data into a structured JSON model (one file per device)
- Renders that model as diagrams in up to five formats, including interactive browser-based views with VLAN and VRF filtering

---

## Requirements

**Python 3.9+** — no third-party Python packages required. The data model and all renderers use only the standard library.

**Graphviz** (optional) — required only for the `table` and `mindmap` output formats. Not needed for `mermaid`, `cytoscape`, or `topology`.

Install Graphviz on Windows:
```
winget install graphviz
```
Or download the installer from https://graphviz.org/download/ and tick **"Add Graphviz to the system PATH"** during setup. Verify with `dot -V` in a new terminal.

On Linux:
```
sudo apt install graphviz      # Debian/Ubuntu
sudo dnf install graphviz      # Fedora/RHEL
```

If Graphviz is not installed, the script warns but continues — the `.dot` source file is always written and can be rendered later, and all other output formats are unaffected.

---

## Installation

```
git clone <repo-url>
cd netvis
```

No `pip install` step needed.

---

## Collecting input data

Create one plain-text file per device. The filename should be the device hostname (e.g. `core-sw01.txt`). Paste the output of each show command into the file, preceded by a section header in this format:

```
####### show interfaces status #######
<output here>

####### show interfaces #######
<output here>

####### show running-config #######
<output here>

####### show cdp neighbors detail #######
<output here>

####### show lldp neighbors detail #######
<output here>

####### show ip vrf interfaces #######
<output here>
```

The header text is case-insensitive and the `#` padding can be any length. Only the sections you include will be parsed — missing sections are handled gracefully. At minimum, `show running-config` gives useful output on its own.

**Recommended commands in order of value:**

| Command | What it adds |
|---|---|
| `show interfaces status` | Port status, speed, duplex, VLAN summary |
| `show interfaces` | MAC address, MTU, bandwidth, detailed state |
| `show running-config` | Full config — mode, VLANs, VRF, IP, descriptions |
| `show cdp neighbors detail` | Connected device names, ports, IPs, platforms |
| `show lldp neighbors detail` | Same as CDP for non-Cisco or LLDP-only devices |
| `show ip vrf interfaces` | VRF-to-interface mapping confirmation |

Place all device files in `sample_data/` or pass file paths directly on the command line.

---

## Usage

```
# Process all .txt files in sample_data/ with all output formats
py main.py

# Process specific files
py main.py core-sw01.txt switch1.txt switch2.txt

# Choose a specific output format
py main.py --format cytoscape switch1.txt

# Generate interactive topology across multiple devices
py main.py --format topology core-sw01.txt switch1.txt switch2.txt

# Remove unconfigured / unused ports from output
py main.py --hide-unused switch1.txt

# Combine options freely
py main.py --format topology --hide-unused --output diagrams *.txt
```

---

## Output formats

Five formats are available. Select with `--format <name>` or use `all` (the default) to generate everything.

### `table` — Port configuration table
A Graphviz diagram with the switch represented as an HTML table. Each row is one physical interface showing port name, description, mode, VLAN(s), VRF, and any connected neighbour. Colour-coded by port status and mode.

Outputs: `<hostname>.dot`, `<hostname>.png`, `<hostname>.svg`
Requires: Graphviz

### `mindmap` — Radial mindmap
A Graphviz diagram using the `twopi` radial layout engine. The switch sits at the centre, interfaces radiate outward as individual nodes, and connected neighbours appear in the outer ring. Colour-coded by mode and status.

Outputs: `<hostname>_mindmap.dot`, `<hostname>_mindmap.png`, `<hostname>_mindmap.svg`
Requires: Graphviz

### `mermaid` — Mermaid mindmap
A text-based mindmap that renders natively in GitHub, GitLab, Obsidian, VS Code (with the Mermaid extension), and Notion. Interfaces are grouped into Trunk/Uplinks, Access Ports, Routed Interfaces, and a collapsed Unused/Down group. No Graphviz or server required.

Outputs: `<hostname>_mindmap.md`, `<hostname>_mindmap.html`
Requires: nothing (HTML loads mermaid.js from CDN on first open)

### `cytoscape` — Interactive single-device diagram
A fully self-contained HTML file. Open by double-clicking — no server or install required. Features:

- **Layout switcher**: Concentric (switch centre, interfaces ring, neighbours outer) / Hierarchy / Force-directed / Circle / Grid — changes layout without reloading
- **Filter buttons**: All / Connected / Trunk / Access / Neighbours
- **VLAN chips**: click any VLAN to highlight every port carrying it across the diagram
- **VRF chips**: click any VRF to highlight all ports in that VRF (bar hidden automatically on devices with no VRFs)
- **Search**: matches port name, description, IP address, neighbour hostname, VRF name
- **Detail panel**: click any node to see all parsed fields for that port or neighbour
- VLAN and VRF selections are mutually exclusive — selecting one clears the other

Outputs: `<hostname>_cytoscape.html`
Requires: nothing (loads Cytoscape.js from cdnjs on first open)

### `topology` — Interactive multi-device topology
The same interactive HTML approach as `cytoscape` but across all devices simultaneously. Takes a list of Device objects and produces a single file.

**Three-tier node hierarchy:**
```
Switch (octagon)
  └── Physical interface (circle, colour by mode/status)
        └── Sub-interface (diamond, purple)
```

**Edge types:**
- Dashed grey: ownership (switch→port, port→sub-interface)
- Bold blue: resolved inter-device link (both ends known, drawn between interface nodes)
- Solid purple: sub-interface ownership
- Orange: neighbour link to external/unknown device

**Inter-device link resolution**: when both ends of a CDP/LLDP neighbour relationship are present in the parsed dataset, the edge is drawn between the specific interface nodes on each device. When only one end is known, a placeholder neighbour node is used. Duplicate links (reported by both devices via CDP) are deduplicated automatically.

Additional controls beyond the single-device view:
- **Depth control**: Full 3-tier / Physical only (hides sub-interfaces) / Devices only
- **Filter**: All / Devices only / Inter-device links / Sub-interfaces
- VLAN and VRF chips highlight across all devices simultaneously

Outputs: `topology_cytoscape.html`
Requires: nothing (loads Cytoscape.js from cdnjs on first open)

---

## Options reference

```
py main.py [files ...] [options]

Positional arguments:
  files               Input .txt files. Globs accepted (e.g. *.txt).
                      Defaults to sample_data/*.txt if omitted.

Options:
  --format FORMAT     Output format. Choices:
                        table      : port-table diagram (Graphviz)
                        mindmap    : radial mindmap (Graphviz)
                        mermaid    : Mermaid mindmap (.md + .html)
                        cytoscape  : interactive single-device HTML
                        topology   : interactive multi-device HTML
                        all        : all five formats (default)

  --output DIR, -o    Output directory. Default: ./output

  --hide-unused       Remove unused/unconfigured ports from all output.
                      Use --hide-mode to control which ports are removed.

  --hide-mode MODE    Which ports to hide when --hide-unused is set.
                        all          : union of all three below (default)
                        notconnect   : link-down ports that are not admin-shut
                        disabled     : admin-shutdown ports
                        unconfigured : ports with no description, on VLAN 1,
                                       with no neighbour, not trunk/routed/LAG
                      SVIs and loopbacks are never removed regardless of mode.
```

**Examples:**

```
# Interactive topology, hide unused ports, custom output dir
py main.py --format topology --hide-unused --output diagrams *.txt

# Single device, Cytoscape only, show everything
py main.py --format cytoscape core-sw01.txt

# All formats for two devices, remove only admin-shutdown ports
py main.py --hide-unused --hide-mode disabled switch1.txt switch2.txt

# Mermaid only — no Graphviz needed
py main.py --format mermaid *.txt
```

---

## Project structure

```
netvis/
├── main.py                              # CLI entry point
├── merger.py                            # Combines parser outputs into Device model
├── models/
│   └── device.py                        # Device, Interface, Neighbor dataclasses
├── parsers/
│   ├── interfaces_status.py             # show interfaces status
│   ├── interfaces_detail.py             # show interfaces (verbose)
│   ├── running_config.py                # show running-config
│   └── neighbors.py                     # show cdp/lldp neighbors detail
├── renderers/
│   ├── graphviz_renderer.py             # Table layout
│   ├── graphviz_mindmap_renderer.py     # Radial mindmap (twopi)
│   ├── mermaid_renderer.py              # Mermaid .md + .html
│   ├── cytoscape_renderer.py            # Interactive single-device HTML
│   └── cytoscape_topology_renderer.py   # Interactive multi-device HTML
├── sample_data/                         # Example device files
└── output/                              # Generated files (created on first run)
```

The JSON data model (`output/<hostname>.json`) is always written regardless of which formats are selected. It can be used as input to other tools or for inspection.

---

## How it works

### Parse pipeline

```
Raw CLI text
    │
    ├── interfaces_status parser   → partial Interface objects (status, speed, VLAN)
    ├── interfaces_detail parser   → partial Interface objects (MAC, MTU, physical state)
    ├── running_config parser      → partial Interface objects (mode, VLANs, VRF, IP)
    └── neighbors parser           → Neighbor objects (device name, port, IP, platform)
                │
                ▼
           merger.py
        (combines all sources, priority: config > detail > status)
                │
                ▼
           Device object
        (hostname, interfaces dict, sub-interface relationships)
                │
                ▼
    ┌──────────┬──────────┬───────────┬────────────┐
  table     mindmap    mermaid   cytoscape    topology
```

### Interface name normalisation

All interface name variants are normalised to a canonical short form before being used as dictionary keys. This ensures data from different show commands for the same port always merges correctly:

```
GigabitEthernet0/1  →  Gi0/1
Gi 0/1              →  Gi0/1
gi0/1               →  Gi0/1
GigabitEthernet0/1.10  →  Gi0/1.10
```

### Sub-interface handling

Sub-interfaces (e.g. `Gi0/1.10`) are detected by the pattern `\d+\.\d+$` in the interface name. After merging, the `parent_interface` (`Gi0/1`) and `subif_id` (`10`) fields are derived automatically. The `physical_interfaces()` method excludes sub-interfaces; they are accessed via `subinterfaces()` or `subinterfaces_of(parent_name)`.

Sub-interfaces are populated from `show running-config` (via `encapsulation dot1Q`) and from `show interfaces` (the verbose form). They carry: encapsulation VLAN, IP address, VRF, description, and status.

### Inter-device link resolution (topology renderer)

The topology renderer builds a device map keyed by both bare hostname and FQDN. For each interface with a CDP/LLDP neighbour, it looks up the neighbour name in the map. If found, a resolved interlink edge is drawn between the two specific interface nodes. If not found, a placeholder neighbour node is created. A deduplication set prevents the same physical link appearing twice when both devices report it.

---

## Known limitations and caveats

### Parser coverage

- **`show interfaces status`** only — without `show interfaces` (verbose) or `show running-config`, MAC address, MTU, IP address, VRF, and mode detail will be missing.
- **`show running-config`** is the highest-priority source for all L2/L3 config. If it is absent, mode, VLAN, VRF, and IP data come from the other commands where available.
- **`show ip vrf interfaces`** is supplementary. VRF data is primarily read from `ip vrf forwarding` lines in the running config.
- **`show etherchannel summary`** is not yet parsed. Port-channel membership is inferred from `channel-group` lines in the running config, but LAG detail (LACP state, member port status) is not available.

### CDP / LLDP

- **CDP is Cisco-proprietary.** It has no standard data model and will only be present if CDP is enabled on both devices.
- **LLDP** parser is implemented and handles the same data as CDP, but has been tested against generated sample data only, not real device output. Results should be verified against a live device before relying on it.
- When neither CDP nor LLDP data is available (disabled, or the section is absent from the input file), all neighbour fields are simply empty — the script does not fail.
- **Neighbour device names** in CDP output are often FQDNs (`switch1.example.com`) while the hostname in config is a bare name (`switch1`). The topology renderer handles this by indexing both variants, but an unusual naming convention could cause a link to remain unresolved (showing as a placeholder rather than a full interlink).

### Platform support

- Tested against **IOS and IOS-XE** show output formats. NX-OS uses different column layouts and command output formats — parsers will partially work but may miss or misparse some fields.
- **Interface name prefixes** supported: `GigabitEthernet` (Gi), `FastEthernet` (Fa), `TenGigabitEthernet` (Te), `TwentyFiveGigE` (Twe), `FortyGigabitEthernet` (Fo), `HundredGigE` (Hu), `Port-channel` (Po), `Ethernet` (Et), `Vlan` (Vl), `Loopback` (Lo). Other prefixes are stored as-is.

### Topology renderer

- Inter-device links are resolved by matching CDP/LLDP data. If the remote device's file is not included in the same run, that link remains a placeholder. Run all device files together for full resolution.
- The `--hide-unused` filter applies before the topology renderer. Ports hidden by the filter will not appear as link endpoints — if a hidden port is the connected end of a known link, that link will be absent from the topology diagram.

### Windows-specific

- All file writes use `encoding='utf-8'` explicitly. Python on Windows defaults to the system locale (cp1252), which cannot encode many Unicode characters and would raise `UnicodeEncodeError` without this.
- Graphviz must be installed separately and its `bin/` directory must be on the system PATH. Open a new terminal after installation for the PATH change to take effect. Verify with `dot -V`.

### Cytoscape / Mermaid HTML files

- Both rely on loading a JavaScript library from a CDN (cdnjs.cloudflare.com for Cytoscape, jsdelivr.net for Mermaid) on first open. They will not render on a machine with no internet access. The Graphviz `.png` and `.svg` outputs are fully self-contained for offline use.
- Tested in Chrome and Firefox. Edge and Safari should work but have not been explicitly tested.

### Data model

- The data model uses plain Python dataclasses. There is no input validation — a malformed or unexpected show-command format may produce empty or incorrect field values silently rather than raising an error. Check the JSON output to verify parsed data before relying on diagrams.
- OpenConfig and IETF YANG models were considered as the canonical schema but deferred. The current dataclass structure loosely mirrors the OpenConfig interface hierarchy and could be migrated to pyangbind-generated classes in future without changing the parsers or renderers.

---

## Suggested next steps

The following were identified during development but not yet implemented:

- **SSH collection script** — a companion script using Netmiko or Scrapli to SSH to devices and collect all required show commands automatically, writing them into the expected file format
- **`show etherchannel summary` parser** — to display LAG membership, LACP state, and member port detail accurately
- **LLDP validation** — test the LLDP parser against real device output and fix any format differences
- **NX-OS support** — NX-OS uses different column widths and some different command names; a platform-detection step followed by NX-OS-specific parser variants would extend coverage
- **Pydantic v2 migration** — replacing the dataclasses with Pydantic models would add input validation, cleaner error messages on malformed input, and free JSON schema generation
- **Topology export** — adding a draw.io XML renderer so diagrams can be opened and edited in draw.io or Confluence
