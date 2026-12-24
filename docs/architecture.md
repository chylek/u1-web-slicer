---
title: Architecture
description: Modules, state and persistence, operations and the HTTP API of U1 Web Slicer.
---

# Architecture

## Modules

| File | Role |
|---|---|
| `server.py` | HTTP server (stdlib `ThreadingHTTPServer`): REST API, SSE, static files, slicing jobs, zip import |
| `session.py` | The single source of truth: scene state, every edit operation (`Session.op`), undo history, profiles, colour plans, layout (arrange, prime tower) |
| `threemf.py` | Orca/Bambu 3MF parser and writer, STL import, primitives, plate grid maths |
| `paintree.py` | Orca `TriangleSelector` paint trees (`paint_color`): codec, subdivision, region painting |
| `colormix.py` | FilamentMixer pigment blend (same model as Snapmaker Orca), CIEDE2000, mix recipe search |
| `gcodeprev.py` | G-code to a compact binary toolpath for the layer preview |
| `thumbs.py` | Software renderer for the thumbnails embedded in the G-code |
| `printer.py` | Moonraker client: status, upload/print, camera keep-alive (minimal WebSocket client) |
| `mcp_server.py` | stdio MCP server; thin wrapper over the HTTP API (checks the arguments against its own tool schemas) |
| `config.py` | Environment / `.env` configuration |
| `static/` | Browser UI: `app.js` (three.js scene, panels, gizmo, painting, preview), `style.css`, generated JSON data |
| `tools/` | Generators for the JSON data in `static/` from a Snapmaker Orca source tree |

## State and persistence

`U1WEB_DATA/session/`:

- `state.json`: the current state (objects with 3MF row-vector matrices, filaments, mixes, prime tower,
  print-setting overrides, last slice result).
- `history.db`: SQLite table of state snapshots for undo/redo (depth 2000). Snapshots are small because geometry
  is referenced, not copied.
- Every file is written whole or not at all. When `state.json` can't be read, the session starts from the newest undo
  step that can; steps whose files are damaged are skipped. A damaged `history.db` is kept as `history.db.damaged` and the
  undo steps start anew.
- `blobs/`: immutable geometry. `s-<shape>.pkl` holds a mesh once; `g-<gid>.pkl` holds part names and paint for a
  geometry id. Any edit to parts, paint or names produces a new gid (copy-on-write); unreferenced blobs are
  garbage-collected at start-up. `c-<hash>.json` are project config versions.
- `profiles.json`, `filaments.user.json`: the user's own presets (outside the undo history). A damaged one is kept as
  `<name>.damaged`. `state.profiles_rev` counts the changes to the print and object profiles.
- `checkout/`: single-object 3MF exports locked for external editing (MCP `checkout_object`). The locks are in
  `state.json` but not part of undo, like the last object number: `oN` is never used for a second object.

Only the geometry of the current scene and the meshes of the last 20 steps are kept in memory; undo reads the rest from
`blobs/`.

Slicing jobs live in `U1WEB_DATA/<job id>/` (`in.3mf`, `plate_1.gcode`, `result.json`, preview, thumbnail).
After each slice only the 50 newest and those of the current result are kept. Folders without the marker file
`.u1web-job` (made by versions before 0.6) are never deleted: remove them by hand if you need the space.

One slice runs at a time. A second `POST /api/slice` of the same kind waits for the running one and returns its result
(`joined`); plates that still have fresh G-code are not sliced again; opening another project aborts the slice.

`server.py` binds its port before it opens the session: a second server ends there, without cleaning up or writing
anything in the data folder of the first.

## Operations

Every mutation is `POST /api/op {"op": "<name>", ...}` handled by `Session.op`, which validates, applies,
re-checks the prime tower, records an undo snapshot with a readable label and broadcasts the new state to every
SSE listener. An op is all or nothing: when any part of it fails (also the write to disk), the session is as before and
the reply says why. Objects checked out by an agent reject ops without the checkout token, and so do ops on the whole
scene (colour mapping, removing a filament, ...) that would change such an object; moving it or its plate is fine.

- Setting values are checked against `static/schema.json` (`"filament"`: types and ranges of the filament keys) and
  stored the way Orca writes them: `true` becomes `1`, `0,45` becomes `0.45`.
- `set_object` and `set_part` change only the fields that are sent. `settings: {key: value | null}` changes single
  settings (null = back to the global value), `cfg` replaces them all.
- `set_filament {filament, colour?, preset?, values?}` is the whole filament dialog as one undo step.
- Yes/no fields (`all`, `force`, `start`, `overwrite`, ...) take only `true` or `false`, never a text (`session.flag`).
- `set_wipe {x, y, plate?}` refuses a place where the footprint of the tower leaves the bed.
- Transforms change the matrix that is there instead of building a new one, so a mirrored or skewed object stays that way.
  `scale` may be negative (mirror).
- `paint_brush` stroke centres and the `paint_region` selectors are plate coordinates in mm. A brush stroke only reaches
  the surface that is connected to the touched point, like Orca's.

### Prime tower

`Session.tower(plate)` is the only place that decides whether Orca will print a tower on a plate, and how big: from the
filaments of the solid and modifier parts, the paint, the supports and raft, and the settings (`enable_prime_tower`,
`by object`, spiral vase). Every edit then places the towers that a plate needs. `state.wipe` holds the result for the
windows, one entry per plate: `need`, `pos`, `fps` (footprint around the position, brim included; null = no tower).

The footprint is a guess on the safe side until the plate is sliced; then the size measured in its G-code counts, for as
long as the guess stays the same (`wipe.seen`). When a tower stuck out of the bed, the plate is sliced again.

## HTTP API (summary)

Every request gets a JSON reply; a failure is a 4xx/5xx with `{"error": "<readable>"}` (502 = the printer). A POST whose
`Origin` names another host than `Host` is refused (403), so a reverse proxy has to pass the original `Host` on.

| Method and path | Purpose |
|---|---|
| `GET /api/state`, `GET /api/events` | full state; SSE stream of state pushes |
| `GET /api/summary` | compact model-friendly view (used by MCP) |
| `GET /api/geo/<gid>`, `GET /api/paint/<gid>` | mesh (base64 float32) and paint for one geometry |
| `POST /api/op` | any edit operation |
| `POST /api/undo`, `/api/redo`, `GET /api/history` | history |
| `GET /api/files`, `POST /api/open`, `/api/new`, `/api/upload`, `/api/add`, `/api/add_path`, `/api/save` | projects and models |
| `POST /api/slice`, `GET /api/slice_progress`, `GET /job/<id>/...` | slicing, G-code, preview, thumbnail |
| `GET /api/profiles`, `POST /api/profiles/save`, `/api/profiles/delete` | print profiles |
| `GET /api/filaments`, `POST /api/filaments/save`, `/api/filaments/delete` | filament presets |
| `GET /api/colours/plan`, `/api/colours/used`, `/api/colours/palette` | colour mapping and mixing |
| `GET /api/printer`, `/api/printer/camera.jpg`, `POST /api/printer/sync`, `/api/printer/send` | printer |

The replies of open, upload, add and add_path have `warnings`: what the file holds that u1web can't keep
(`threemf.parse`).

`GET /api/colours/plan` returns the `filaments` it was made for, with `loaded`; op `apply_colour_map {filaments, map}`
gets them back unchanged, so another spool in the printer meanwhile changes nothing. Options are never on a filament that
isn't loaded, and only filaments of one type are mixed. The op also loads the material presets (`Session._put_spools`,
shared with the printer sync).

`POST /api/printer/send {plate?, name?, start?, overwrite?, stale_ok?}` answers `{"exists": true, "file": ...}` when the
printer's file list has that name, and `{"stale": true, "error": ...}` when the plate changed after it was sliced; nothing
is sent then. The default name is the project's, plus `_plateN` when there are several plates.

`POST /api/save {name}` answers `{"ok": false, "exists": true, "name": ...}` and writes nothing when the file exists and
is not this project's own; `overwrite: true` replaces it.

## Orca specifics worth knowing

- The CLI needs a writable `--datadir` and `HOME` (both under `U1WEB_DATA`), and `--allow-newer-file`.
- Each plate is sliced as its own one-plate 3MF; the U1 prints plates one after another.
- An object floating above the bed makes Orca fail with an "empty layer" error, so the server checks first.
- Mixed filaments are rows in `mixed_filament_definitions`; their virtual filament ids follow the physical ones. Rows
  that Orca would skip are dropped on load (`known_mixes`), the others keep their text, because it may hold more than we
  show (a layer pattern, surface offsets). A pair prints in whole layers (`colormix.layers`).
- Orca fades a gradient only where it is painted, reads wall and infill filaments only from the part, and turns the
  triangles of a painted inside-out mesh round. `Session._merged` and `threemf.build` see to that; the first two go only
  into the file that is sliced, not into a saved project.
- A profile of ours names only what it changes. `PRESETS` fills the rest from the U1 base project, so that applying one
  resets everything; on open, what differs from the named profile becomes the overrides (`Session._find_changes`).
- Flow-variant filament keys are interleaved per `filament_flow_step_size` (see `threemf.per_slot`, `threemf.resize_slots`).
