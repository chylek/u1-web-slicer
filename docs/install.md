---
title: Install
description: Install U1 Web Slicer with Docker or from a checkout, and configure it for your Snapmaker U1.
---

# Install

## Docker (recommended)

The image bundles the server and the Snapmaker Orca CLI. It needs an **x86-64 Linux** host with Docker. Orca is not
published for ARM, so a Raspberry Pi will not work.

```sh
mkdir u1web && cd u1web
curl -fsSLO https://raw.githubusercontent.com/chylek/u1-web-slicer/main/deploy/docker-compose.yml
# edit U1_HOST (your printer) and user (id -u:id -g) in docker-compose.yml
mkdir data && docker compose up -d          # http://<host>:3060
```

Update with `docker compose pull && docker compose up -d`. The session, undo history, your presets and models live
in `./data` and survive updates. To update deliberately, pin a version, e.g.
`image: ghcr.io/chylek/u1-web-slicer:0.5.0`.

To try it, upload [demo-cube.3mf](https://github.com/chylek/u1-web-slicer/raw/main/examples/demo-cube.3mf) from the
project menu: a painted cube with a Full Spectrum orange side.

### Install as a phone app

Open the page on the phone and use the browser's "Install app" / "Add to home screen". This needs HTTPS, for
example behind the reverse proxy in
[nginx.conf.example](https://github.com/chylek/u1-web-slicer/blob/main/deploy/nginx.conf.example).

## Without Docker

Python 3.11+ with Pillow, and Snapmaker Orca 2.4.2+ (`snapmaker-orca`, from its AppImage):

```sh
git clone https://github.com/chylek/u1-web-slicer && cd u1-web-slicer
cp deploy/env.example .env      # paths, printer address, U1WEB_ORCA_BIN
python3 server.py               # http://<host>:3060
```

A systemd unit is in [deploy/u1web.service](https://github.com/chylek/u1-web-slicer/blob/main/deploy/u1web.service).
Only one server may use a data folder; a second one on the same port ends with a message.

## Configuration

Environment variables (the `environment:` block in Docker), or a `.env` file next to `server.py`:

| Variable                  | Default                                        | Meaning                                                            |
| ------------------------- | ---------------------------------------------- | ------------------------------------------------------------------ |
| `U1WEB_DATA`              | `/data` in Docker, else `~/.local/share/u1web` | jobs, session state, undo history, user presets                    |
| `U1WEB_MODELS`            | `<data>/models`                                | folder of model subfolders; saved projects go to `<models>/u1web/` |
| `U1WEB_PORT`              | `3060`                                         | HTTP port                                                          |
| `U1WEB_ORCA_CONTAINER`    | empty                                          | run the Orca CLI in another container via `docker exec`            |
| `U1WEB_DATA_IN_CONTAINER` | `/jobs`                                        | where `U1WEB_DATA` is mounted inside that container                |
| `U1WEB_ORCA_BIN`          | `/opt/orca/bin/snapmaker-orca`                 | slicer executable                                                  |
| `U1_HOST`                 | unset                                          | printer Moonraker `host:port`, e.g. `192.168.1.10:7125`            |
| `U1WEB_URL`               | `http://127.0.0.1:<port>`                      | where the MCP server finds the web server                          |
| `U1WEB_AUTOSTART`         | unset                                          | `1`: the MCP server starts `server.py` when nothing answers; never together with systemd or Docker |

## Security

There is **no login** and **one shared session**, intended for one household on a trusted LAN: whoever can open
the page can edit, slice, upload and start prints. Do not expose it to the internet. For access control use a
reverse proxy with authentication or a VPN (WireGuard, Tailscale). The nginx example only allows private
address ranges. Requests sent by other web sites through your browser are refused; for this the proxy must keep
the `Host` header (`proxy_set_header Host $host`, as in the example).
