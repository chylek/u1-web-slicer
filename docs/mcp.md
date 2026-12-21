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

`send_to_printer` starts a print only when asked to explicitly.
