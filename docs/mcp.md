---
title: AI agents (MCP)
description: Let an AI agent such as Claude inspect and edit your Snapmaker U1 slicing session through the U1 Web Slicer MCP server.
---

# AI agents (MCP)

`mcp_server.py` is a dependency-free stdio [MCP](https://modelcontextprotocol.io) server. The agent works on the
same live session as the browser, so you see its edits immediately and can undo them.

Register it in your client, for example Claude Code's `.mcp.json`:

```json
{
  "mcpServers": {
    "u1web": {"type": "stdio", "command": "docker", "args": ["exec", "-i", "u1web", "python3", "mcp_server.py"]}
  }
}
```

From a checkout use `"command": "python3", "args": ["/path/to/u1-web-slicer/mcp_server.py"]`.

The MCP server talks to the web server (`U1WEB_URL`, normally on the same computer), so that one has to run. A call made
while it restarts waits up to 15 seconds for it. If you don't run it as a service, set `U1WEB_AUTOSTART=1` in `.env`:
then a tool call starts `server.py` when nothing answers (log: `<data>/server.log`). Leave it out with systemd or
Docker, or the copy takes the port and the service can't start again.

Ask it things like _"make the roof red and the walls a 50/50 mix of white and yellow, then slice plate 2"_.

## Tools

| Area                | Tools                                                                                                                               |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Scene and files     | `get_scene`, `list_files`, `open_project`, `new_project`, `add_model`, `save_project`                                               |
| Objects             | `transform_object`, `duplicate_object`, `split_object`, `delete_object`, `arrange`, `merge_objects`, `detach_part`, `add_primitive` |
| Plates              | `add_plate`, `delete_plate`, `set_plate`, `set_wipe_tower`                                                                          |
| Parts               | `add_part`, `set_part`, `remove_part`                                                                                               |
| Filaments           | `list_filament_presets`, `set_filament_preset`, `set_filament_temps`, `save_filament_preset`, `set_filament`                        |
| Colour              | `paint_region`, `add_mix`, `remove_mix`, `colour_plan`, `map_colours`, `replace_colour`, `mixable_colours`                          |
| Settings            | `find_settings`, `set_settings`, `list_profiles`, `apply_profile`, `save_profile`                                                   |
| Slicing and printer | `slice`, `printer_status`, `sync_printer_colours`, `send_to_printer`                                                                |
| History             | `undo`, `redo`, `history`                                                                                                           |
| External editing    | `checkout_object`, `checkin_object`, `release_object`                                                                               |

## Good to know

- `send_to_printer` starts a print only with `start: true`, and the agent is told to do so only when you ask for it.
  Without a `name` the file is called like the project, with `_plateN` when there are several plates.
- An edit that fails changes nothing, and the reply says what is wrong. Setting values are checked like in Orca; an
  argument that is missing, unknown or of the wrong kind is named.
- Nothing is overwritten unasked: `save_project` and `send_to_printer` answer `exists: true` when the file belongs to
  something else, and want `overwrite: true`. `stale: true` means that the plate changed after it was sliced.
- `open_project` and `add_model` list in `warnings` what of a file can't be kept, `slice` lists in `merged` which
  objects it joined. A slice with `ok: true` and an `error` has plates that failed beside good ones.
- `slice` answers when it is done, which can take minutes. If your client gives up earlier, calling it again waits for
  the slice that is running. When that one was started before the last change, the project is sliced again; an answer
  with `stale: true` and a `note` means that somebody changed the project during that slice too.
- `get_scene` shows what an object acts as (`role`), who has it checked out (`locked_by`) and which settings you changed
  on top of the print profile (`my_changes`); `apply_profile` can `keep` those.
- `find_settings` returns 25 settings in full, best matches first, and only the keys of the others.

## Files with the Docker setup

The tools run inside the container and see its folders, the agent usually doesn't. With the `docker-compose.yml` of this
project `/data` in the container is `./data` next to that file:

- `checkout_object` returns `path` (`/data/session/checkout/...`) and `data_path` (`session/checkout/...`): edit
  `./data/<data_path>` on the host, then call `checkin_object` without a path.
- For `add_model` and `open_project` put the file into a folder below `./data/models` and pass its path from there, for
  example `toys/car.stl`.
