# U1 Web Slicer

A phone-first web slicer for the **Snapmaker U1** (four toolheads, Full Spectrum colour mixing). It runs on a small
home server, drives the real **Snapmaker Orca** slicing engine through its command line, and sends the result to the
printer over Moonraker. Every browser tab, phone and AI agent (via MCP) edits the same live session.

**Documentation:** https://adam.chylek.eu/u1-web-slicer/ (install, user guide, MCP tools, architecture).

It is deliberately not a universal slicer: the printer profile, presets and printer integration are U1-only.

![Prepare view on a phone, after slicing the demo cube](docs/screenshot.png)

## Features

- **Projects**: open Orca/Bambu 3MF projects (multi-plate, painted, with modifiers), import STL / 3MF / ZIP, save back
  to an Orca-compatible 3MF.
- **Scene editing**: move / rotate / scale gizmo tuned for touch, lay on face, drop to bed, duplicate, arrange
  (spills onto new plates), multiple plates, per-object and per-part settings, modifiers, negative volumes,
  support blockers/enforcers (each volume can be moved / rotated / scaled on its own with the gizmo), primitives;
  an accessory placed floating on a model (a hat) is merged into it when slicing.
- **Colour**: filament per object or part, colour painting with Orca-compatible paint trees (brush and fill),
  Full Spectrum mixes of 2-4 filaments with pigment-accurate preview, Z-gradient mixes (colour fades with height), mapping a model's colours onto the
  filaments loaded in the printer (CIEDE2000).
- **Settings**: all ~300 Orca print settings with search, help texts and basic/advanced levels; built-in U1
  process and filament presets; your own profiles. Switching profile keeps your own changes on request.
- **Slicing**: Snapmaker Orca CLI per plate, live progress, time and filament use, 3D G-code layer preview
  (shaded extrusion beads), thumbnails embedded for the printer screen, automatic prime tower placement (brim included,
  kept on the bed: an overflowing tower is moved in and the plate re-sliced).
- **Printer**: status, temperatures, RFID filament colours, camera with ETA, upload or upload-and-print.
- **Undo/redo** for every edit, shared across all clients and persisted on disk.
- **MCP server** with 48 tools so an AI agent can inspect and edit the same session the user sees.

## How it works

```
browser (static/, vanilla JS + three.js) ──REST + SSE──┐
                                                        ├── server.py ── session.py (state, ops, undo history)
AI agent ── stdio ── mcp_server.py ──────── HTTP ───────┘        │
                                                                 ├── threemf.py   3MF read/write
                                                                 ├── snapmaker-orca --slice  (bundled in the image)
                                                                 └── printer.py   Moonraker (status, upload, camera)
```

The server holds **one global session**. Browsers are views: they render the state pushed over Server-Sent Events
and send every edit as an operation (`POST /api/op`). See [docs/architecture.md](docs/architecture.md) for the
modules, data layout and HTTP API.

## Install (Docker)

The image bundles the server and the Snapmaker Orca CLI. It needs an x86-64 Linux host with Docker; Orca is not
published for ARM, so a Raspberry Pi will not work.

```sh
mkdir u1web && cd u1web
curl -fsSLO https://raw.githubusercontent.com/chylek/u1-web-slicer/main/deploy/docker-compose.yml
# edit U1_HOST (your printer) and user (id -u:id -g) in docker-compose.yml
mkdir data && docker compose up -d          # http://<host>:3060
```

**Updates:** `docker compose pull && docker compose up -d`. Your session, history, presets and models live in
`./data` and survive updates. Releases are listed on the GitHub releases page; pin a version
(`image: ghcr.io/chylek/u1-web-slicer:0.1.0`) if you prefer to update deliberately.

To try it, upload [examples/demo-cube.3mf](examples/demo-cube.3mf) from the project menu: a painted cube with a
Full Spectrum orange side (rebuilt by `tools/make_demo.py`).

Open the page on a phone and use the browser's "Install app" to get it as a full-screen app (needs HTTPS, for
example behind the reverse proxy in [deploy/nginx.conf.example](deploy/nginx.conf.example)).

### Without Docker

Python 3.11+ with Pillow, plus a Snapmaker Orca 2.4.2+ install (`snapmaker-orca`, from its AppImage):

```sh
git clone https://github.com/chylek/u1-web-slicer && cd u1-web-slicer
cp deploy/env.example .env      # paths, printer address, U1WEB_ORCA_BIN
python3 server.py               # http://<host>:3060
```

A systemd unit is in [deploy/u1web.service](deploy/u1web.service).

## Configuration

Environment variables (in Docker: the `environment:` block), or a `.env` file next to `server.py` for a checkout:

| Variable                  | Default                                        | Meaning                                                                    |
| ------------------------- | ---------------------------------------------- | -------------------------------------------------------------------------- |
| `U1WEB_DATA`              | `/data` in Docker, else `~/.local/share/u1web` | jobs, session state, undo history, user presets                            |
| `U1WEB_MODELS`            | `<data>/models`                                | folder of model subfolders; saved projects go to `<models>/u1web/`         |
| `U1WEB_PORT`              | `3060`                                         | HTTP port                                                                  |
| `U1WEB_ORCA_CONTAINER`    | empty                                          | run the Orca CLI in another container via `docker exec` instead of locally |
| `U1WEB_DATA_IN_CONTAINER` | `/jobs`                                        | where `U1WEB_DATA` is mounted inside that container                        |
| `U1WEB_ORCA_BIN`          | `/opt/orca/bin/snapmaker-orca`                 | slicer executable                                                          |
| `U1_HOST`                 | unset                                          | printer Moonraker `host:port`, e.g. `192.168.1.10:7125`                    |
| `U1WEB_URL`               | `http://127.0.0.1:<port>`                      | where the MCP server finds the web server                                  |
| `U1WEB_AUTOSTART`         | unset                                          | `1`: the MCP server starts `server.py` when nothing answers; never together with systemd or Docker |

## Security model

There is **no login** and **one shared session**. This is intentional for a single household on a trusted LAN:
whoever can open the page can edit the plate, slice, upload files and start prints. Do not expose it to the
internet. If you need access control, put it behind a reverse proxy that authenticates (HTTP basic auth, an SSO
proxy, or a VPN such as WireGuard/Tailscale). The provided nginx example only allows private address ranges.

Hardening that is in place: uploads and zip extraction are confined to the models folder (no path traversal),
zips are limited to 2000 files / 1 GB, starting a print is refused while the printer is busy, and so are requests that
another web site sends through your browser. The MCP `add_model` and `checkin_object` tools also accept absolute paths,
because they run on the server for a trusted local agent.

## MCP (AI agents)

`mcp_server.py` is a dependency-free stdio MCP server that talks to the running `server.py` (and starts it only when
`U1WEB_AUTOSTART=1` is set). Register it in your client, for example Claude Code's `.mcp.json`:

```json
{
  "mcpServers": {
    "u1web": {"type": "stdio", "command": "docker", "args": ["exec", "-i", "u1web", "python3", "mcp_server.py"]}
  }
}
```

From a checkout, use `"command": "python3", "args": ["/path/to/u1-web-slicer/mcp_server.py"]` instead. The tools and how
files are shared with a container: [docs/mcp.md](docs/mcp.md).

Ask it things like "make the roof red and the walls a 50/50 mix of white and yellow, then slice plate 2".

## Releases

Tags are plain versions without a "v" (`0.1.0`). Pushing one runs the checks, publishes the image to
`ghcr.io/chylek/u1-web-slicer` as `<version>`, `<version>-orca<orca version>` and `latest`, and creates a GitHub
release with generated notes ([.github/workflows/release.yml](.github/workflows/release.yml)):

```sh
git tag 0.1.0 && git push origin 0.1.0
```

## Development

```sh
uv run --with pillow --with pytest pytest     # tests (no Orca needed)
uvx ruff format . && uvx ruff check .         # Python format + lint
git config core.hooksPath .githooks             # pre-commit: the same format/lint checks as CI
npm install && npm run fmt && npm run lint    # front-end format + lint (prettier, eslint)
python3 threemf.py some.3mf                   # most modules have a self-check: python3 <module>.py
```

`static/schema.json`, `presets.json`, `filaments.json` and `mixer.json` are generated from a Snapmaker Orca source
checkout by the scripts in `tools/` (see their docstrings). There is no front-end build step.

## Third-party code and data

- [three.js](https://threejs.org) r170 with `OrbitControls` and a modified `TransformControls` (MIT), vendored in
  `static/vendor/`. Changes are marked `u1web:`.
- FilamentMixer pigment mixing coefficients (MIT, Justin Hayes), as shipped in Snapmaker Orca, in `static/mixer.json`.
- `base_project_settings.config`, `static/schema.json`, `presets.json` and `filaments.json` are derived from
  [Snapmaker Orca](https://github.com/Snapmaker/OrcaSlicer) profiles and option definitions (AGPL-3.0), and some
  file-format logic (paint trees, plate layout, mixed filaments) follows its source.
- The Docker image bundles Snapmaker Orca (AGPL-3.0), unmodified, from its official AppImage; source:
  https://github.com/Snapmaker/OrcaSlicer. Without Docker it runs as a separate program you install yourself.

## License

Copyright (C) 2026 Adam Chylek.

This program is free software: you can redistribute it and/or modify it under the terms of the
[GNU Affero General Public License](LICENSE) as published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version. It is distributed WITHOUT ANY WARRANTY.

In short: if you run a modified version as a network service, offer its source to the users of that service.
The MIT-licensed parts listed above keep their own licences.
