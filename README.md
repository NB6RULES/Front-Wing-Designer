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
> Same app plus the **AI designer** (button next to the part bar, or **Ctrl+I**): paste your own API key (Anthropic
> Claude, OpenAI, Google Gemini, or any OpenAI-compatible endpoint such as OpenRouter, LM Studio or Ollama), describe
> the part you are on (the **front wing**, **rear wing** or **nose cone**) in words, optionally attach reference
> photos, and it builds the part and loads it into the editor.
> Open the newest **ai-v1.N** pre-release on the page above and download `FrontWingDesigner-AI.exe`.
>
> - **Ask for a new part or a change:** *"3-element hill-climb front wing, 640 mm half span, flaps curl up into the
>   endplate"*, *"high-downforce 3-element rear wing, 950 mm wide"*, *"long slender nose, tip 200 mm high"* or
>   *"open the slot gaps to 12 mm"*. With **Edit current design** ticked the AI sees your current part and changes
>   only what you ask for. The **Examples** menu has ideas for each part.
> - **Exact geometry from the app:** the AI does not guess flap coordinates. It asks the app to *place* each flap
>   at a slot gap and overlap, to *curl* tips, *auto-fit* the endplate and set the *ride height*, so the slots are exact.
>   For the nose it sets the shape numbers; your imported chassis profile stays as it is.
> - **Your car stays your car:** the car placement (car front point, rear axle, axis direction) and the rule limits
>   are always kept, whatever the AI sends.
> - **Checked before loading:** intersecting elements, parts below the ground, the clearance, the rear-wing rule
>   limits (height, width) and the nose cone touching the front wing are checked first. Problems are sent back to
>   the AI for up to two automatic repair rounds.
> - **Undo and history:** every result is saved as a complete project in `%APPDATA%\FrontWingDesigner\ai_history`
>   (it opens in the app with all three parts; *Save JSON as...* gives it any name) and **Ctrl+Z** undoes it.
> - **Your key stays on your PC:** it goes only to the provider you pick. *Remember key* stores it encrypted for your
>   Windows user (DPAPI); **AI > Forget saved API keys** removes it. You pay the provider for what you use.
> - **Separate updates:** the AI edition updates itself to newer AI builds only. The stable app below stays as it was.

A desktop tool for designing a motorsport **aero package**: a multi-element **front wing**, a **rear wing** and a
**nose cone**, all in one project. You can check them in 2D and 3D, run a quick **OpenFOAM CFD** on them, and export
finished **STEP solids** plus point clouds for SolidWorks (**Insert > Curve > Curve Through XYZ Points**).

> **New here? Read the [User guide](docs/USER_GUIDE.md)** – step by step, with pictures of every tab and button
> (also inside the app: **F1** or **? User guide**).

> Windows: click the green button and run the `.exe`; nothing needs installing. SmartScreen may warn because the EXE is
> unsigned (*More info > Run anyway*). A new EXE is built automatically by GitHub Actions on every push to `main`.

### Automatic updates
When it starts, the app checks GitHub for a newer release. If there is one, it shows the release notes with
**Update now / Skip this version / Later**. *Update now* downloads the new EXE, swaps it in place of the old file and
restarts; it offers to save your project first. You can also use **Help > Check for updates** at any time, or switch the
startup check off in the same menu. (Auto-update is included from v1.2 onwards. If you have v1.1, download once more with the button above.)

![Side profile editor](docs/side_profile.png)

## One project, three parts
The bar at the top switches between **Front wing | Rear wing | Nose cone | CFD**. Each part has its own tabs on the
left, with sections you can fold away, and the views on the right follow the part you're working on (the 3D view can
show the other parts in grey).

Everything lives in **one project file** (`.fwd.json`): the front wing, rear wing, nose cone and CFD settings. Old
single-wing files still open (as the front wing). The front wing is still stored at the top of the file, so older
versions of the app can open the front wing of a new project.

The car reference (car front point, car axis direction and rear axle) is shared: set it in one part's Export tab and
the other parts follow.

## Features
### Front and rear wing
- **Wing type presets:** 1 to 4 element front wings and 1 to 3 element rear wings (main plane plus flaps), with elements added or removed freely
- **Aerofoil types:** NACA 4-digit, NACA 5-digit (standard and reflex), Joukowski, Kármán–Trefftz (with trailing-edge angle) and imported `.dat` files (Selig or Lednicer, e.g. from airfoiltools.com). Every type can be inverted for downforce and given a trailing-edge thickness.
- **Profile planes:** the midplane profile, the profile next to the endplate, any number of planes in between, and offsetting or copying the midplane
- **Side profile editor:** pick any plane, then drag elements, scroll to change angle, Ctrl+scroll to change chord, and pivot about the LE, 25% chord or TE. It shows live slot gap and overlap, clash detection and a ground-clearance check.
- **Snap to fit and the gap between elements:** type the gap once in the yellow bar above the Side view (**Gap between elements**, Ctrl+G) and every flap on every plane snaps to it. With **Snap to fit** on (default) every flap keeps its slot:
  - **gap** = closest distance to the element in front, **overlap** = that element's TE X minus this flap's LE X.
  - Different gaps per flap: Section tab > *Gap between elements (per flap)*.
  - Drag a flap and it slides along its slot with the gap locked. Move, turn or re-chord anything in front of it (or change its aerofoil or the planform) and the flaps behind follow.
  - *Snap all planes to these gaps* (Section tab, or the Edit menu) lines every plane up at once.
  - Angles and chords move in clean steps, and the main element catches the ground-clearance line. Ctrl+drag moves freely.
  - The endplate can stay fitted around the profiles (*Keep fitted while editing*), and endplate corner points snap to a 1 mm grid and line up with their neighbours.
- **Planform helper:** sweep, dihedral, taper and twist
- **Endplate:** rectangle, raked or freeform (drag the corners), auto-fit, corner radius, thickness and an optional footplate. Ride height can be set in one click.
- **Curved / angled endplates for outwash:** toe-out (with a chosen pivot), a smooth rear curve kicking outboard around the front tyre, front curve (for an S shape), cant (lean) angle, and constant-thickness or aerofoil plan section. Presets are included, and the tip-to-endplate gaps are checked live.
- **Tips end inside the endplate:** every element stops on the endplate's mid-surface, flat or curved, so nothing pokes out past the endplate. No more trimming the wing tips in SolidWorks.
- **Rear wing:** placed from the **rear axle centreline** (see [Placing the parts on your car](#placing-the-parts-on-your-car-export-tab)), with rule checks in the Wing tab: highest point 900 mm, rear aerofoil width 950 mm and rear overhang 1000 mm behind the rear axle (Motorsport UK NCR single-seater limits; you can change them).
- **Sweep path:** through the LE, 25%, 50%, TE or any chord %, as a spline or a straight line, with LE and TE guide curves for SolidWorks sweeps and lofts

### Nose cone
![Nose cone](docs/nose_cone.png)
- **Chassis front profile from DXF or SVG:** the outline of the chassis front face (seen from the front). It reads DXF lines, arcs, circles, ellipses, (LW)polylines with bulges and splines, and SVG paths, polylines, polygons, rects, circles and ellipses (with group transforms). Pieces are chained into the outline automatically, a half profile (centreline to one side) is mirrored, and units are detected (or pick mm / cm / m / inch). Without a file, a generic chassis front is used.
- **Size and position:** overall length (tip to chassis front face), a parallel run at the chassis, the chassis profile's height above the ground and the tip height. Drag the tip (length + height) or the chassis bottom in the Side view.
- **Shape:** top line, bottom line and plan width each as Smooth, Elliptical, Von Kármán (Haack), Power series or Straight, with tip roundness / fullness sliders, plus how square the tip cross-section is.
- **On the car:** *Tip onto the car front point* puts the tip on the same car front point the wings use, and the Checks list shows the gap between the nose and the front wing.
- **Export:** a STEP solid (`NoseCone`), loft section curves, side and plan guide curves, a section table, the SolidWorks macro and a README.

### Aerofoil CFD (2D)
![Aerofoil CFD](docs/guide/aero_cfd.png)
The **Aerofoil CFD (2D)** view runs a panel-method CFD on the element you select – or the whole multi-element
plane – exactly as drawn: its aerofoil, angle, slot gaps and height above a moving road (ground effect by mirror
images). Flow field (speed or pressure with streamlines), surface Cp, polars with a stall estimate, downforce / drag
per metre of span, and CSV / DXF / PNG exports. It updates by itself as you design. Ported from
[airfoil-cfd-studio](https://github.com/NB6RULES/airfoil-cfd-studio) and extended to several elements and the ground.

### Measure
**Measure** (Side view, or press **M**) shows the origin; click a point to get its X / Y / Z distance from the origin
(and in car coordinates), click a second point for the distance between them – also across planes.

### CFD (OpenFOAM)
Run a quick steady CFD of any mix of front wing, rear wing, nose cone and your own car body from the **CFD** part. See
[CFD with OpenFOAM](#cfd-with-openfoam-wsl) below.

### General
- **SolidWorks-style 3D view:** rotate, pan, zoom to the cursor, tilt, a **Space-bar view selector** (standard views, Isometric/Trimetric/Dimetric, saved views) and zoom to fit. There is also a plan view, and a front view for the nose cone.
- **Export:** profiles, endplate, footplate, paths and guides as `.txt`, a STEP solid model, the project `.json`, a section table `.csv` and a SolidWorks import guide and macro
- **Undo/redo** across all parts, save/open projects, and **automatic updates** from GitHub releases
- **Drag & drop:** drop a project (`.fwd.json`) onto the window to open it, an aerofoil (`.dat`) to use it on the selected element, a chassis profile (`.dxf` / `.svg`) for the nose cone, or a car body (`.stl` / `.obj` / `.ply` / `.step` / `.iges`) for the CFD. You can also drag a project onto the EXE icon, or use *Open with*.

## Controls
| Side profile (X-Z) | |
|---|---|
| Click / drag | select / move element (Snap on: flaps slide along their slot) |
| Ctrl+drag | move freely (no snapping) |
| Wheel / Shift+wheel | angle ±0.5° / ±0.1° |
| Ctrl+wheel | chord ±5 mm (Ctrl+Shift ±1 mm) |
| Arrow keys | nudge 1 mm (Shift 0.1 mm) |
| Toolbar *gap* / *overlap* + Enter | snap the selected flap to that slot |
| Nose cone: drag the circle / square | tip (length + height) / chassis profile height |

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

### Placing the parts on your car (Export tab)
- **Relative to car front** (front wing, nose cone): use this when your car CAD's origin is somewhere else, e.g. at the rear axle. Enter:
  - the car front point (nose tip on the centreline) as X, Y, Z from the car's origin,
  - that point's height above the ground,
  - whether the car's **+X points forward or rearward**,
  - how far the wing's front-most point sits behind the nose (negative = ahead of it).
- **Relative to rear axle** (rear wing): enter
  - the rear axle point (rear wheel axis on the car centreline) as X, Y, Z in the car's coordinates,
  - the axle's height above the ground (about the rear tyre radius),
  - the car axis direction,
  - how far the wing's rear-most point sits behind the axle (the overhang).

  *Take centreline + ground from the car front point* fills in Y and Z for you. New projects start with the rear axle
  3600 mm behind the car front point (an F4-sized car), and the placement box warns if the axle is unusually close to
  the car front, so enter your own car's axle X.
- **Offsets:** a plain X/Y/Z shift of the part's coordinates.

With the first two, the export is already in the car's coordinates, so the curves and solids land in the right place
when imported. A live preview shows the X/Y/Z range the part will occupy. Exports can be in mm or m.
**Element angle:** a positive angle raises the trailing edge, which gives more downforce on an inverted profile.

## Export folder
```
FrontWing_v1/
  profiles/  P00_Midplane_E1_Main.txt ...      one curve per plane per element
  paths/     Path_E1_Main_25pc.txt, Guide_E1_Main_LE.txt, Guide_E1_Main_TE.txt ...
  endplate/  Endplate_inner_face.txt, Endplate_outer_face.txt, Footplate_*.txt
  all_curves/  a flat copy of every curve .txt above - point a SolidWorks batch-import macro here
  FrontWing_v1.step   section_table.csv   FrontWing_v1.fwd.json   README_SolidWorks_import.txt
```
The rear wing exports the same way (under its own name), and the nose cone writes its section curves, guide curves,
`NoseCone` STEP solid and section table to its own folder. The `.fwd.json` written with an export is the whole project,
so it opens straight back into the app.
`all_curves/` holds only curve files (no README or CSV) and is emptied at the start of each export, so a macro never picks up stale curves.

### Finished solid model (STEP)
Tick **STEP solid model** in Export (it's on by default) and the export also writes **`<Name>.step`**: every element, the endplate and the footplate (or the nose cone) as real **solid bodies** with smooth B-spline surfaces, placed in your car coordinates. Open it in SolidWorks (multibody part) or import it straight into Star-CCM+. Nothing needs rebuilding. Tick **both sides** to get the full mirrored wing, with each element as one body across the centreline.

- Elements are lofted through every plane you defined, with a flat trailing-edge face.
- Each element runs into the endplate and **ends on the endplate's mid-surface**: a flat end face for a flat endplate, a curved one that follows a toed, curved or canted endplate. The short piece inside the endplate is a separate `<element>_tip` body, so nothing sticks out of the endplate's outer face.
- The endplate and footplate are separate bodies. Where the wing tips run into the endplate or the footplate sits under it, the bodies overlap slightly, so a *Combine / Unite* gives one watertight part.
- Every build checks the STEP output with OpenCascade (valid closed solids, volumes match the designed sections) for the front wing, the rear wing and the nose cone.

### One-click SolidWorks import (macro)
Every export also writes **`Import_to_SolidWorks.swb`** (plus a `.bas` copy). To use it, open a new Part (MMGS), go to **Tools > Macro > Run**, set the file type to `*.swb`, and pick the macro. It:
1. inserts every curve from `all_curves/`;
2. for every aerofoil profile, creates a **plane through it**, a **sketch with the curve converted** into it, and a **line closing the blunt trailing edge** (coincident with both spline ends), so the sketches are ready for Loft or Sweep.

Names are kept short: the sketch `Main_P0`, its plane `Main_P0_pl` and the curve `Main_P0_c` (P0 = midplane, counting outboard), plus `Main_path`, `Main_LE`, `Main_TE`, `EP_inner`, `EP_mid3`, `FP_bottom`, and so on.

The macro finds the curves itself: first `all_curves` next to the macro, then the last export from the app, and otherwise it asks you to pick the folder. So you can also keep one `.swp` copy (import the `.bas`) and it will always load your latest export. Options such as skipping the TE line are constants at the top of the macro.
`README_SolidWorks_import.txt` has the step-by-step SolidWorks method: setting units, importing curves, converting them to sketches, sweeping or lofting with guide curves, and building the endplate, footplate and mirror.

## CFD with OpenFOAM (WSL)
![CFD setup](docs/cfd_setup.png)

The app already builds the geometry, so it writes a complete OpenFOAM case itself and runs it in **WSL Ubuntu** on your
own PC: watertight STL surfaces of every part, a moving-ground wind tunnel (blockMesh), snappyHexMesh with boundary
layers, and a steady k-omega SST simpleFoam run with force monitors on every element.

**One-time setup (Windows 10/11)**
1. In PowerShell (as administrator) run `wsl --install -d Ubuntu`, restart, then open Ubuntu once and create your Linux user.
2. In the app, open **CFD** and click **Install OpenFOAM in WSL...**. It opens an Ubuntu window that adds the openfoam.com repository and installs the newest OpenFOAM plus gmsh (it asks for your Linux password). Or do it by hand in Ubuntu:
   ```bash
   curl -s https://dl.openfoam.com/add-debian-repo.sh | sudo bash
   sudo apt-get install openfoam2606-default gmsh     # or the newest openfoamNNNN-default
   ```
3. Click **Check WSL / OpenFOAM**: it shows the distro, OpenFOAM version, gmsh, CPU cores and memory.

**Running a case**
1. Tick the parts to simulate. Optionally add a **car body**: STL, OBJ and PLY are read directly, STEP / IGES are meshed with gmsh inside WSL. Export the car in the same coordinates as your CAD, without the wings and nose.
2. Set the speed (default 50 m/s), air density and viscosity, then the mesh (Coarse / Medium / Fine), half car (symmetry plane at the centreline), boundary layers, iterations and CPU cores. For the aero balance, set the wheelbase; the rear axle comes from the rear wing's placement.
3. Click **▶ RUN CFD**. The case is written to your cases folder (Documents\FrontWingDesigner_CFD), copied to `~/FrontWingDesigner_CFD` inside WSL (the fast Linux disk), meshed and solved there. The residuals and forces plot live.
4. **Results:** downforce, drag, **SCz, SCx, L/D** for the total and for each part and element, and the **aero balance** (front-axle share, from the pitch moment about the rear axle). They are averaged over the last 15% of iterations and saved in the case as `results.csv` / `fwd_results.json`. Every run also adds a line to `cfd_history.csv` in the cases folder, so you can compare your design iterations in the Results tab.
5. To look at the flow field, set **Copy back** to *Full results (for ParaView)* and open `case.foam` in ParaView.

This is a quick comparison tool for design iterations (wheels don't rotate and a car body is a fixed wall), not a
replacement for a validated Star-CCM+ setup. Ubuntu's own `openfoam` package (v1912) meshes and solves, but its force
monitors fail; the app then re-runs without them and tells you to install the openfoam.com build.
**Write case only** writes the case without running it, and `Allrun.fwd` in the case runs it by hand in WSL.

## Run from source / build locally
```bash
pip install numpy matplotlib pillow
python wing_designer.py
```
On Windows you can instead double-click `run_from_source.bat`, or use `build_exe.bat` to build the EXE locally.
Tests: `python tests/smoke_test.py`, `python tests/cfd_test.py` and (with `pip install cadquery-ocp`)
`python tests/step_validate.py`.
