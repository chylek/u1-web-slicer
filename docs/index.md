---
layout: home
title: U1 Web Slicer
description: Phone-first web slicer for the Snapmaker U1 with Full Spectrum colour mixing, colour painting, printer integration and an MCP server for AI agents.
---

**U1 Web Slicer** is a self-hosted, phone-first web slicer for the **Snapmaker U1** 4-toolhead 3D printer. It runs
on a small home server, slices with the real **Snapmaker Orca** engine (OrcaSlicer fork) and sends the G-code to the
printer over Moonraker. Every phone, browser tab and AI agent edits the same live session.

![Prepare view on a phone](screenshot.png)

[Source on GitHub](https://github.com/chylek/u1-web-slicer) · [Install](install.md) · [User guide](guide.md) ·
[AI agents (MCP)](mcp.md) · [Architecture](architecture.md)

## What it does

- **Open and save Orca / Bambu Studio 3MF projects**: multi-plate, painted, with modifiers. Import STL, 3MF or ZIP.
- **Edit the plate on a phone**: touch gizmo for move / rotate / scale, lay on face, drop to bed, duplicate,
  auto-arrange onto several plates, per-object and per-part settings, modifiers, negative volumes, support
  blockers and enforcers.
- **Multi-colour printing**: filament per object or part, colour painting (brush and fill) stored as Orca paint
  data, **Full Spectrum colour mixing** of 2-4 filaments with a pigment-accurate preview, Z-gradient mixes, and
  mapping a model's colours onto the filaments loaded in the printer.
- **All ~300 Orca print settings** with search, help texts and basic / advanced levels, the U1 process and
  filament presets, and your own profiles.
- **Slicing** per plate with live progress, print time and filament use, a 3D layer preview, thumbnails for the
  printer screen and automatic prime (wipe) tower placement.
- **Printer**: status, temperatures, RFID filament colours, camera, upload or upload-and-print.
- **Undo / redo** for every edit, shared by all clients and kept on disk.
- **MCP server** (48 tools) so an AI agent such as Claude can inspect and edit the same scene you see.

## Why

The Snapmaker U1 is a four-toolhead printer, and its desktop slicer needs a PC. This project lets you load,
recolour, tweak and print a project from the phone next to the printer, without a desktop session, while still
getting exactly the G-code Snapmaker Orca would produce.

It is deliberately not a universal slicer: the printer profile, presets and printer integration are U1-only.

## Licence

AGPL-3.0-or-later. The Docker image bundles Snapmaker Orca (AGPL-3.0) unmodified.
