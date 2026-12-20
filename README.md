# hue-e131-bridge

A low-latency **ANSI E1.31 (sACN)** and **DDP (Distributed Display Protocol)** to **Philips Hue Entertainment** bridge.

`hue-e131-bridge` exposes a Philips Hue Entertainment Area as a patch of 3-channel (RGB) fixtures, allowing lighting consoles and sequencers (QLC+, grandMA, ETC Eos, xLights, FPP, Resolume) to control Philips Hue lights in real time over DTLS while returning control to normal household lighting when the desk is disabled or offline.

---

## Features

- **E1.31, DDP & Test Chase Protocols (`--protocol`):** Runs one dedicated protocol receiver thread at a time (`e131`, `ddp` on UDP `4048`, or `test` for continuous left-to-right channel chase).
- **Desk Enable Switch (Default DMX 512):** Supports a DMX control channel (`>= 128` enables, `< 128` releases), auto mode (`control_channel: -1`, active when any fixture channel is non-zero and released after `timeout` seconds of all-zero), or disabled (`0` / `null`), plus inactivity timeout release.
- **Low-Latency Frame Dispatch:** Orders fixtures left-to-right by X position, deduplicates unchanged frames, and sends all channels atomically in one RGB DTLS frame.
- **YAML Configuration & Pairing:** Reads optional `config.yaml` / `config.yml`, `auth.json`, and `bridge.json` from `HUE_E131_DATA_DIR` or `--data-dir` (default `./data`).

---

## Installation

### Prerequisites

- Python `3.10+` (or Podman/Quadlet for container deployment)
- Philips Hue Bridge v2 with an **Entertainment Area** configured in the Philips Hue app

Install the required [`hue-entertainment-pykit` fork](https://github.com/nkaminski/hue-entertainment-pykit/tree/feat/pyopenssl-dtls) (for Python 3.13/3.14 `pyOpenSSL` DTLS 1.2 + `PSK-AES128-GCM-SHA256` and multi-channel `set_input()` support) together with this package:

```bash
pip install "https://github.com/nkaminski/hue-entertainment-pykit/archive/091aadbeaf364edbcfad1e240135967e13df6afc.tar.gz" .
```

For editable/development installation with linting tools:

```bash
pip install "https://github.com/nkaminski/hue-entertainment-pykit/archive/091aadbeaf364edbcfad1e240135967e13df6afc.tar.gz" -e ".[dev]"
```

---

## Quick Start

### 1. Pair with Your Philips Hue Bridge

Press the physical **Link** button on your Hue Bridge when prompted:

```bash
hue-e131-bridge pair --bridge-ip 192.0.2.10
```

### 2. List Available Entertainment Areas

```bash
hue-e131-bridge --list-areas
```

### 3. Configure & Start the Bridge

Copy [`config.example.yaml`](config.example.yaml) to `data/config.yaml` (all fields optional) and run `hue-e131-bridge`:

```yaml
bridge_ip: 192.0.2.10
area_name: Media Room
protocol: e131      # e131, ddp, or test
universe: 1
ddp_port: 4048
start_channel: 1
control_channel: 512  # 1..512 channel, -1 for auto (any non-zero), 0/null to disable
control_threshold: 128
fps: 25.0
timeout: 2.0
```

```bash
hue-e131-bridge
```

---

## Configuration & CLI Reference

### Environment Variables

| Variable | Description | Default |
| :--- | :--- | :--- |
| `HUE_E131_DATA_DIR` | Directory path for `auth.json`, `bridge.json`, and optional `config.yaml`. | `./data` |

### Command-Line Options (`hue-e131-bridge`)

All tuning options live in `config.yaml`; only minimal operational flags are exposed on the CLI:

| Option | Description | Default |
| :--- | :--- | :--- |
| `--pair` / `pair` | Pair with a Hue Bridge via the link button (60s timeout) and exit. | `False` |
| `--bridge-ip <IP>` | Hue Bridge IP address (overrides `bridge_ip` in `config.yaml`). | Saved / mDNS |
| `--data-dir <PATH>` | Directory for auth, metadata, and `config.yaml` (overrides `$HUE_E131_DATA_DIR`). | `./data` |
| `--protocol {e131,ddp,test}` | Input protocol override. | `e131` |
| `--list-areas` | List Entertainment Areas on the selected Hue Bridge and exit. | `False` |

---

## Running with Podman & Quadlet

The repository includes a [`Containerfile`](Containerfile) (`docker.io/library/python:3.14-slim`), a hardened rootless Quadlet unit ([`quadlet/hue-e131-bridge.container`](quadlet/hue-e131-bridge.container)) using the pinned GHCR image `ghcr.io/nkaminski/hue-e131-bridge:0.1.2` (`ReadOnly=true`, `DropCapability=ALL`, `NoNewPrivileges=true`), and a small dispatcher script ([`quadlet/hue-e131-ctl`](quadlet/hue-e131-ctl)):

```bash
./quadlet/hue-e131-ctl build                           # Optional local build
./quadlet/hue-e131-ctl pair --bridge-ip 192.0.2.10     # Pair with your Hue Bridge
./quadlet/hue-e131-ctl list-areas                      # List Entertainment Areas
./quadlet/hue-e131-ctl install                         # Install and start rootless Quadlet service
./quadlet/hue-e131-ctl logs                            # Follow service logs
```

Configure the service via `~/.config/hue-e131-bridge/config.yaml` and run `systemctl --user restart hue-e131-bridge`. To keep the rootless service running after logout, run `loginctl enable-linger "$USER"`.

---

## Performance & Latency

Wire-to-wire latency measured on a live rootless Podman (`Network=host`, Fedora 43, Intel Xeon D-1736NT @ 2.70 GHz) instance using nanosecond `tcpdump` packet timestamps from DDP ingress (UDP `4048`) to Hue Entertainment DTLS 1.2 (`PSK-AES128-GCM-SHA256`) egress (UDP `2100`, 7 RGB channels, `n = 418` dispatched frames over 25 s, excluding periodic `9.5 s` DTLS keepalives):

| Metric | Wire-to-Wire Latency |
| :--- | :--- |
| Min | `0.089 ms` (`89 µs`) |
| Median (p50) | `0.155 ms` (`155 µs`) |
| Mean | `0.162 ms` (`162 µs`) |
| p95 | `0.236 ms` (`236 µs`) |
| p99 | `0.264 ms` (`264 µs`) |
| Max | `0.388 ms` (`388 µs`) |

Software bridge overhead stays under `0.4 ms` (<1% of the Hue Bridge's native `40 ms` / `25 Hz` Zigbee broadcast tick; Hue bulb firmware adds ~`50–70 ms` of optical smoothing).

---

## Python API Usage

```python
from hue_entertainment_pykit import Discovery, Entertainment, Streaming
from hue_e131_bridge import BridgeConfig, E131HueBridge, configure_data_dir

configure_data_dir("~/.config/hue-e131-bridge")

bridge = next(iter(Discovery().discover_bridges().values()))
entertainment = Entertainment(bridge)
config = next(iter(entertainment.get_entertainment_configs().values()))
streaming = Streaming(bridge, config, entertainment.get_ent_conf_repo())

e131_bridge = E131HueBridge(
    streaming=streaming,
    entertainment_config=config,
    settings=BridgeConfig(protocol="e131", universe=1, start_channel=1, control_channel=512),
)
print(e131_bridge.format_patch_table())
e131_bridge.start()
```

---

## Upstream References

- [Philips Hue Entertainment API](https://developers.meethue.com/develop/hue-entertainment/)
- [hue-entertainment-pykit (`feat/pyopenssl-dtls` fork)](https://github.com/nkaminski/hue-entertainment-pykit/tree/feat/pyopenssl-dtls)
- [ANSI E1.31 (sACN) Standard](https://tsp.esta.org/tsp/documents/published_docs.php)
- [Distributed Display Protocol (DDP)](http://www.3waylabs.com/ddp/)

---

## License

Released under the [MIT License](LICENSE).  
Author: **Nash Kaminski**

*Note: Generative AI was used to assist in the development of this project.*
