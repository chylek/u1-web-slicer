---
title: User guide
description: How to open projects, edit the plate, paint and mix colours, change print settings, slice and print on the Snapmaker U1 with U1 Web Slicer.
---

# User guide

The screen is the 3D plate with floating panels: the **top bar** (project menu, Prepare / Layers, camera, undo,
redo, save), the **tool bar** on the left and a **bottom sheet** with three tabs: **Objects**, **Filaments** and
**Print**. On a wide screen the sheet becomes a side panel. Drag or tap its handle to resize it.

## Projects

- **Project menu** (folder icon, top left): open a 3MF from the models folder, upload files from the phone, start a
  new project. Opening replaces the session; adding (the **+** tool) puts models on the current plate and
  arranges them.
- Projects from Orca or Bambu Studio keep plates, paint (colours, supports, seam, fuzzy skin), modifiers, per-object
  settings and mixes. What can't be kept is listed when you open the file: pauses and other G-code at a height, settings
  for a height range, variable layer height, brim ears, plate names and settings of a single plate, objects set to not
  printable.
- 3MF files from other programs: units, names and up to four colours are read.
- A project for another printer gets the U1's settings when you slice it or choose a profile. What you have set here
  stays, and a material without a U1 preset is named.
- **Save** writes `<models>/u1web/<name>.3mf`, which opens in Snapmaker Orca too. The applied print profile is
  stored in the file and preselected when you open it again. A file of that name that belongs to another project is
  only replaced after a confirmation.
- A new project starts on the **0.20mm Standard** profile.

## Editing the plate

- Tap an object to select it; the gizmo moves, rotates or scales it. The tool bar has lay on face, drop to bed,
  duplicate, split, arrange, paint, the object settings dialog and delete. A copy goes to the nearest free spot; when
  there is none, the app says so.
- **Plates**: arrange can spill objects onto new plates; each plate is sliced and printed separately.
- **Gap** (under the object list): the space arrange leaves between objects, 6 mm by default. Smaller fits more on a
  plate, but brims of neighbours may touch. The prime tower always keeps at
  least 6 mm, the bed edge at least 3 mm.
- **Object settings** (sliders icon): name, position, rotation, scale or size in mm, and per-object print
  settings. Empty fields inherit the project value.
- **Parts**: modifiers (own settings for a region), negative volumes, support blockers and enforcers. Each part can
  be moved, rotated and scaled on its own.
- A whole object can also **act as** a modifier, negative volume or support blocker for the objects it overlaps. It then
  goes along when they are arranged or put on another plate.
- An object above the bed that touches another one (a hat on a head) is joined with it when you slice, and the result
  says so; undo takes them apart again. One that touches nothing, lies outside the bed or is too tall is refused with its
  name.

## Colour

- **Filaments tab**: up to four physical filaments (colour, material preset, temperatures) plus **mixes**. A project
  from another printer may have more; an object that uses filament 5 or higher can't be sliced before its colours are
  mapped or filaments are removed.
- Tap an object's colour chip to give it (or one part) a filament or a mix.
- **Paint** tool: brush or fill on the model surface, saved as Orca paint data.
- **Full Spectrum mixes**: blend 2-4 filaments in fixed ratios, or a **Z gradient** that fades between two
  filaments with height. The preview uses the same pigment model as Snapmaker Orca. Two filaments alternate in whole
  layers, 1:1, 2:1, 3:1 …: 60/40 prints as 67/33, and the app shows it so. A gradient over a small range or with very
  thin layers prints as one flat blend; the app says when.
- **Printer card**: shows the filaments loaded in the U1 (RFID). "Use the printer's colours" copies them into the
  project; "Map colours to the printer…" recolours a model made for other filaments onto what is loaded, using the
  closest colour or mix (CIEDE2000). Empty heads are not used and different materials are not mixed. Another material,
  or a Snapmaker spool with a preset of its own, also loads that preset; the message lists it. The colours you set are
  written into the G-code, so the printer's print screen shows them.

## Print settings and profiles

- **Print tab → Profiles**: the Snapmaker U1 process presets (0.08-0.28 mm) and your saved profiles. Switching
  profile can keep your own changes. "(modified)" means settings differ from the profile, also in a project you open
  again. Saving your settings as a profile makes it the current one.
- **Print settings**: all ~300 Orca options grouped like Orca's Print tab, with search and a help text per
  option (tap the label). A value Orca could not use is refused with the allowed range or choices.
  - **Show advanced** hides or shows the advanced options.
  - **Show changed** lists only the settings that differ from the profile (in an object's dialog: the ones the
    object overrides). ↺ next to a changed value restores the profile value.

## Slicing and printing

- **Slice** slices every plate with objects (or one plate). The result card shows time, grams per filament and a
  G-code download.
- **Layers** mode shows the toolpaths: layer range or single layer, coloured by filament or by feature type.
- The prime tower appears as soon as a plate needs one (a second colour, painted or as an own part, or supports with
  another filament) and is placed automatically, including its brim; if it would hang off the bed it is moved and the
  plate re-sliced. Printing several objects one after the other ("By object") and spiral vase work without a tower.
- **Send to U1** uploads the G-code; **Print now** uploads and starts it (refused while the printer is busy).

## Undo

Every edit is undoable, from any client, and the history survives restarts. An edit that fails changes nothing.
