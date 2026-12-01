<p align="center"><img src="assets/icon.png" width="128" alt="Front Wing Designer logo"></p>

<h1 align="center">Front Wing Designer</h1>

<p align="center">
  <a href="https://github.com/NB6RULES/Front-Wing-Designer/releases/latest/download/FrontWingDesigner.exe">
    <img src="https://img.shields.io/badge/Download-FrontWingDesigner.exe-2ea44f?style=for-the-badge&logo=windows&logoColor=white" alt="Download FrontWingDesigner.exe">
  </a>
  <br>
  <sub>or go to <b><a href="https://nadecbiju.me/frontwing">nadecbiju.me/frontwing</a></b> (always the latest build)</sub>
  <br>
  <a href="https://github.com/NB6RULES/Front-Wing-Designer/releases/latest"><img src="https://img.shields.io/github/v/release/NB6RULES/Front-Wing-Designer?label=latest&style=flat-square" alt="latest release"></a>
  <a href="https://github.com/NB6RULES/Front-Wing-Designer/actions/workflows/build-exe.yml"><img src="https://github.com/NB6RULES/Front-Wing-Designer/actions/workflows/build-exe.yml/badge.svg" alt="build"></a>
</p>

> ## AI edition (branch `ai-assistant`)
> <a href="https://github.com/NB6RULES/Front-Wing-Designer/releases?q=ai-v&expanded=true"><img src="https://img.shields.io/badge/Download-FrontWingDesigner--AI.exe-8250df?style=for-the-badge&logo=windows&logoColor=white" alt="Download the AI edition"></a>
>
> Same app plus an **AI** tab: paste your own API key (Anthropic Claude, OpenAI, Google Gemini, or any
> OpenAI-compatible endpoint such as OpenRouter, LM Studio or Ollama), describe the wing in words, optionally
> attach reference photos, and it builds the project JSON for you and loads it into the editor.
> Open the newest **ai-v1.N** pre-release on the page above and download `FrontWingDesigner-AI.exe`.
>
> - **Ask for a new wing or a change:** *"3-element hill-climb wing, 640 mm half span, flaps curl up into the
>   endplate"* or *"open the slot gaps to 12 mm"*. With **Edit current design** ticked the AI sees your current
>   project and changes only what you ask for.
> - **Exact geometry from the app:** the AI does not guess flap coordinates. It asks the app to *place* each flap
>   at a slot gap and overlap, to *curl* tips, *auto-fit* the endplate and set the *ride height*, so the slots are exact.
> - **Checked before loading:** intersecting elements, parts below the ground and the clearance are checked first.
>   Problems are sent back to the AI for up to two automatic repair rounds.
> - **Undo and history:** every result is saved in `%APPDATA%\FrontWingDesigner\ai_history` (Save JSON as... gives it
>   any name) and **Ctrl+Z** undoes it.
> - **Your key stays on your PC:** it goes only to the provider you pick. *Remember key* stores it encrypted for your
>   Windows user (DPAPI); **AI > Forget saved API keys** removes it. You pay the provider for what you use.
> - **Separate updates:** the AI edition updates itself to newer AI builds only. The stable app below stays as it was.

A desktop tool for designing a **multi-element motorsport front wing** and exporting point clouds for SolidWorks
(**Insert > Curve > Curve Through XYZ Points**). You can design the profiles, endplate and sweep paths, check them in 2D and 3D, and export
everything you need to sweep or loft the wing.

> Windows: click the green button and run the `.exe`; nothing needs installing. SmartScreen may warn because the EXE is
> unsigned (*More info > Run anyway*). A new EXE is built automatically by GitHub Actions on every push to `main`.

### Automatic updates
When it starts, the app checks GitHub for a newer release. If there is one, it shows the release notes with
**Update now / Skip this version / Later**. *Update now* downloads the new EXE, swaps it in place of the old file and
restarts; it offers to save your project first. You can also use **Help > Check for updates** at any time, or switch the
startup check off in the same menu. (Auto-update is included from v1.2 onwards. If you have v1.1, download once more with the button above.)

![Side profile editor](docs/side_profile.png)
![3D view](docs/view_3d.png)

## Features
- **Wing type presets:** 1 to 4 elements (main plane plus flaps), with elements added or removed freely
- **Aerofoil types:** NACA 4-digit, NACA 5-digit (standard and reflex), Joukowski, Kármán–Trefftz (with trailing-edge angle) and imported `.dat` files (Selig or Lednicer, e.g. from airfoiltools.com). Every type can be inverted for downforce and given a trailing-edge thickness.
- **Profile planes:** the midplane profile, the profile next to the endplate, any number of planes in between, and offsetting or copying the midplane
- **Side profile editor:** pick any plane, then drag elements, scroll to change angle, Ctrl+scroll to change chord, and pivot about the LE, 25% chord or TE. It shows live slot gap and overlap, clash detection and a ground-clearance check.
- **Planform helper:** sweep, dihedral, taper and twist
- **Endplate:** rectangle, raked or freeform (drag the corners), auto-fit, corner radius, thickness and an optional footplate. Ride height can be set in one click.
- **Curved / angled endplates for outwash:** toe-out (with a chosen pivot), a smooth rear curve kicking outboard around the front tyre, front curve (for an S shape), cant (lean) angle, and constant-thickness or aerofoil plan section. Presets are included. The export adds mid-surface or section loft curves, a trim outline and tip-extension profiles, and the tip-to-endplate gaps are checked live.
- **Sweep path:** through the LE, 25%, 50%, TE or any chord %, as a spline or a straight line, with LE and TE guide curves for SolidWorks sweeps and lofts
- **SolidWorks-style 3D view:** rotate, pan, zoom to the cursor, tilt, a **Space-bar view selector** (standard views, Isometric/Trimetric/Dimetric, saved views) and zoom to fit. There is also a plan view.
- **Export:** profiles, endplate, footplate, paths and guides as `.txt`, plus a project `.json`, a section table `.csv` and a SolidWorks import guide
- **General:** undo/redo, save/open projects, and **automatic updates** from GitHub releases
- **Drag & drop:** drop a project (`.fwd.json`) onto the window to open it, or an aerofoil (`.dat`) to use it on the selected element. You can also drag a project onto the EXE icon, or use *Open with*.

## Controls
| Side profile (X-Z) | |
|---|---|
| Click / drag | select / move element (Shift locks the axis) |
| Wheel / Shift+wheel | angle ±0.5° / ±0.1° |
| Ctrl+wheel | chord ±5 mm (Ctrl+Shift ±1 mm) |
| Arrow keys | nudge 1 mm (Shift 0.1 mm) |

| 3D view (SolidWorks style) | |
|---|---|
| Middle drag (or left drag) | rotate |
| Ctrl+middle drag / right drag | pan |
| Wheel / Shift+drag | zoom (the wheel zooms toward the cursor) |
| Alt+drag, Q / E | tilt (roll) |
| **Space** | view orientation selector |
| F / double middle-click | zoom to fit |
| Arrow keys | rotate 15° (Shift 90°) |

## Coordinates
Inside the app, X points rearward, Y is lateral (car centreline at Y = 0), and Z points up (ground at Z = 0). Units are mm.

### Placing the wing on your car (Export tab)
- **Relative to car front:** use this when your car CAD's origin is somewhere else, e.g. at the rear axle. Enter:
  - the car front point (nose tip on the centreline) as X, Y, Z from the car's origin,
  - that point's height above the ground,
  - whether the car's **+X points forward or rearward**,
  - how far the wing's front-most point sits behind the nose (negative = ahead of it).

  The export is then already in the car's coordinates, so the curves land in the right place when imported. A live preview shows the X/Y/Z range the wing will occupy.
- **Offsets:** a plain X/Y/Z shift of the wing coordinates.

Exports can be in mm or m.
**Element angle:** a positive angle raises the trailing edge, which gives more downforce on an inverted profile.

## Export folder
```
FrontWing_v1/
  profiles/  P00_Midplane_E1_Main.txt ...      one curve per plane per element
  paths/     Path_E1_Main_25pc.txt, Guide_E1_Main_LE.txt, Guide_E1_Main_TE.txt ...
  endplate/  Endplate_inner_face.txt, Endplate_outer_face.txt, Footplate_*.txt
  all_curves/  a flat copy of every curve .txt above - point a SolidWorks batch-import macro here
  section_table.csv   FrontWing_v1.fwd.json   README_SolidWorks_import.txt
```
`all_curves/` holds only curve files (no README or CSV) and is emptied at the start of each export, so a macro never picks up stale curves.

### Finished solid model (STEP)
Tick **STEP solid model** in Export (it's on by default) and the export also writes **`<WingName>.step`**: every element, the endplate and the footplate as real **solid bodies** with smooth B-spline surfaces, placed in your car coordinates. Open it in SolidWorks (multibody part) or import it straight into Star-CCM+. Nothing needs rebuilding. Tick **both sides** to get the full mirrored wing, with each element as one body across the centreline.

- Elements are lofted through every plane you defined, with a flat trailing-edge face and flat end caps.
- Straight or curved endplates and the footplate are separate bodies. Where the wing runs into a curved endplate (tip extension) or the footplate sits under the endplate, the bodies overlap slightly, so a *Combine / Unite* gives one watertight part.
- Every build checks the STEP output with OpenCascade (valid closed solids, volumes match the designed sections).

### One-click SolidWorks import (macro)
Every export also writes **`Import_to_SolidWorks.swb`** (plus a `.bas` copy). To use it, open a new Part (MMGS), go to **Tools > Macro > Run**, set the file type to `*.swb`, and pick the macro. It:
1. inserts every curve from `all_curves/`;
2. for every aerofoil profile, creates a **plane through it**, a **sketch with the curve converted** into it, and a **line closing the blunt trailing edge** (coincident with both spline ends), so the sketches are ready for Loft or Sweep.

Names are kept short: the sketch `Main_P0`, its plane `Main_P0_pl` and the curve `Main_P0_c` (P0 = midplane, counting outboard), plus `Main_path`, `Main_LE`, `Main_TE`, `EP_inner`, `EP_mid3`, `FP_bottom`, and so on.

The macro finds the curves itself: first `all_curves` next to the macro, then the last export from the app, and otherwise it asks you to pick the folder. So you can also keep one `.swp` copy (import the `.bas`) and it will always load your latest export. Options such as skipping the TE line are constants at the top of the macro.
`README_SolidWorks_import.txt` has the step-by-step SolidWorks method: setting units, importing curves, converting them to sketches, sweeping or lofting with guide curves, and building the endplate, footplate and mirror.

## Run from source / build locally
```bash
pip install numpy matplotlib pillow
python wing_designer.py
```
On Windows you can instead double-click `run_from_source.bat`, or use `build_exe.bat` to build the EXE locally.
