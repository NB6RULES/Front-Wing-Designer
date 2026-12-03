# Front Wing Designer – User Guide

This guide shows you, step by step and with pictures, how to use every part of Front Wing Designer and what every button does. You don't need to know any programming. If a word is new to you, look in [Words explained](#words-explained) at the end.

The numbers in orange circles on the pictures match the numbered lists under them.

> **Tip:** this guide is also inside the app: press **F1** or click **? User guide** (top right). Use **Find** at the top of the guide window to search for a word.

---

## 1. What the app does

Front Wing Designer helps you design the aerodynamic parts of a racing car:

- a **front wing** (1 to 4 elements: a main plane and flaps),
- a **rear wing** (1 to 3 elements),
- a **nose cone** (built from the front outline of your chassis).

You can check them in 2D and 3D, see how the air flows round your aerofoils (**Aerofoil CFD**), run a 3D CFD (**OpenFOAM**), and export everything to **SolidWorks** (curves, macro) or as finished **STEP solids**.

---

## 2. Install and start

1. Go to **nadecbiju.me/frontwing** (or the GitHub page) and click the green **Download** button.
2. Double-click **FrontWingDesigner.exe**. Nothing needs installing.
3. If Windows says *"Windows protected your PC"*, click **More info**, then **Run anyway** (the program isn't signed, that's all).
4. The app checks for updates when it starts. If there's a new version it asks you; click **Update now** and it updates and restarts by itself.

---

## 3. The main window

![The main window](guide/main_window.png)

1. **Part buttons** – switch between **Front wing**, **Rear wing**, **Nose cone** and **CFD**. Shortcut: **Alt+1** to **Alt+4**. All of them are saved in **one project file**.
2. **Tabs of the part** – each part has its own tabs (for a wing: Wing, Planes, Section, Endplate, Export).
3. **Controls** – the settings of the tab you picked. Sections with **▾** are open, **▸** are folded away; click a section's title to open or close it.
4. **View tabs** – how you look at the part: **Side view**, **3D view**, **Plan view** (from above), **Aerofoil CFD (2D)** for wings, **Front view** for the nose.
5. **Plane chooser** – which profile plane (slice of the wing) you are looking at and editing. **<** and **>** step through the planes. **Show ▾** switches extra things on and off in the drawing (other planes in grey, the endplate, gap dimensions). **Measure** measures distances (see [Measure](#measure-distances)). **Fit view** zooms to fit.
6. **Yellow snap bar** – **Snap to fit** and the **gap between elements**. See [Snap to fit and the gap between elements](#snap-to-fit-and-the-gap-between-elements).
7. **The drawing** – click and drag elements here.
8. **? User guide** – opens this guide (**F1**).
9. **Status bar** – the app tells you here what just happened (for example *"Every flap on every plane is now at gap 12 mm"*). Look here when you are not sure if something worked.

**Menu bar** (top of the window):

- **File** – New project, Open project (**Ctrl+O**), Save project (**Ctrl+S**), Save project as, Export this part (**Ctrl+E**), Export all parts, Import chassis profile for the nose, Exit.
- **Edit** – Undo (**Ctrl+Z**), Redo (**Ctrl+Y**), Gap between elements (**Ctrl+G**), Snap all flaps to their slot gaps.
- **Part** – the same as the part buttons.
- **Help** – this User guide, Mouse & keyboard controls, SolidWorks import steps, Check for updates, Open GitHub page, About.

---

## 4. Quick start: a front wing in 10 steps

1. Click **Front wing** (top left).
2. In the **Wing** tab, pick a **Preset**, e.g. *Three element (main + 2 flaps)*, and click **Load preset**.
3. Click an element in the **Elements** list and choose its aerofoil (**Aerofoil type**, **NACA code**). Click **Apply to element**.
4. In the yellow bar, type the **Gap between elements**, e.g. `12`, and press **Enter**. Every flap snaps to a 12 mm gap.
5. Drag a flap left or right in the Side view to slide it along its slot. The gap stays at 12 mm.
6. Turn an element with the **mouse wheel** (angle) and **Ctrl + wheel** (chord). The flaps behind follow.
7. Open the **Aerofoil CFD (2D)** view to see how the air flows round it and how much downforce it makes.
8. In the **Endplate** tab, click **Auto-fit endplate now**.
9. In the **Export** tab, set where the wing sits on your car (**Placement**), then click **EXPORT FRONT WING**.
10. **File > Save project** (**Ctrl+S**) to keep your work.

---

## 5. Designing a wing (front or rear), tab by tab

The front wing and the rear wing use the **same tabs**. The differences for the rear wing are in [Rear wing](#9-rear-wing).

### 5.1 Wing tab – type of wing and aerofoils

![The Wing tab](guide/wing_tab.png)

1. **Preset** – a ready-made starting wing (single element, two, three or four elements; the rear wing has its own presets).
2. **Load preset (replaces this wing)** – loads it. It replaces the wing you have (Ctrl+Z brings it back). Your car placement is kept.
3. **Elements (front to rear)** – the list of elements: the first is the **Main** plane, then **Flap1**, **Flap2** … Click one to select it. It is also selected when you click it in the Side view. The columns show its aerofoil, whether it is inverted, and its trailing-edge thickness.
4. **Add element** – adds a flap behind the last element, at the gap shown in the yellow bar. **Remove selected** – deletes the selected element (asks first).
5. **Aerofoil type** and **NACA code** – the shape of the selected element:
   - **NACA 4-digit** (e.g. `4412`: 4 % camber at 40 % chord, 12 % thick) and **NACA 5-digit** (e.g. `23012`),
   - **Joukowski** and **Kármán–Trefftz** (set **Max thickness**, **Max camber** and, for K-T, the **Trailing edge angle**),
   - **Imported .dat** – your own aerofoil file.
6. **Import .dat...** – load an aerofoil file (Selig or Lednicer format, e.g. from airfoiltools.com). You can also drag a `.dat` file onto the window.
7. **Inverted (downforce)** – ticked = the aerofoil is upside down so it pushes the car down. Racing wings are normally inverted.
8. **Trailing edge thickness** – how thick the back edge is in mm (0 = sharp). Real parts need about 0.5–1 mm.
9. **Apply to element** – saves the changes above. With **Snap** on, every gap stays the same even if the new aerofoil is thicker or thinner.
10. **General** (click to open):
    - **Wing name** – used for the exported files.
    - **Side** – which side of the car the wing is designed on (−Y or +Y); the STEP export can mirror it to both sides.
    - **Min ground clearance** – the red dotted line in the Side view (Motorsport UK: 40 mm). The app warns if the wing goes below it.
    - **Points per surface** – how many points each exported curve has.
    - **Rule checks** – **Max height above ground**, **Max overall width**, **Max overhang behind rear axle** (0 = not checked). Used mostly for the rear wing.
    - **Apply** – saves these settings.

### 5.2 Planes tab – the wing along its span

A wing is described by **profile planes**: slices across the wing at different distances from the car's centreline. Between the planes the shape is blended smoothly.

![The Planes tab](guide/planes_tab.png)

1. **List of planes** – click one to make it the plane you edit (the Side view shows it). *Midplane* is at the centre, *Endplate* at the tip.
2. **Name** and **Distance from centreline** – rename a plane or move it outboard / inboard (mm). Click **Apply**.
3. **Buttons**:
   - **Apply** – saves the name / distance.
   - **Add midway** – adds a new plane halfway between this plane and the next.
   - **Add at Y...** – adds a plane at a distance you type.
   - **Delete plane** – removes the selected plane.
   - **Re-interpolate planes** – recalculates the in-between planes from the midplane and the endplate plane.
4. **Planform (sweep, dihedral, taper, twist)** – shapes the whole wing at once:
   - **Apply to** – all elements or just one,
   - **LE sweep** (deg, + = swept back), **Dihedral** (deg, – = drooping to the tip), **Chord taper** (tip ÷ root), **Twist** (tip – root, deg),
   - **Apply planform** – does it. With Snap on, the flaps keep their gaps.
5. **Tip curl** – bends the elements up or down into the endplate near the tip (like F1 wings):
   - **Element**, **Curl starts at |Y|** (mm), **Curl angle at the endplate** (deg, + up / – down), **Planes along the curl**,
   - **Apply tip curl**.
6. **Offset / copy the midplane profile**:
   - **dX**, **dZ**, **d angle**, **dY** – moves / turns the whole midplane profile; **Apply offset to midplane**.
   - **Copy midplane outboard by** … mm – **Create offset copy** makes a new plane with the same profile further out.

### 5.3 Section tab – one profile on one plane

![The Section tab](guide/section_tab.png)

1. **Plane** and **Element** – which element on which plane you are changing (the same as clicking it in the Side view).
2. **Chord** (length of the element, mm), **Angle (TE up = +)** (deg – raising the trailing edge gives more downforce on an inverted element), **Leading edge X** and **Leading edge Z** (where its front point is; Z is the height above the ground).
3. **Apply to ALL planes** – ticked = your change is added to the same element on every plane (as a difference, e.g. "+2°"). Drags and the mouse wheel then move every plane too.
4. **Apply section** – saves the numbers above.
5. **Gap between elements (per flap)** – a table with one row per flap (*Main → Flap1*, *Flap1 → Flap2* …). Type a **Gap** or **Overlap** and press **Enter**: that flap snaps there. Use this when flaps need **different** gaps; for the same gap everywhere use the yellow bar.
6. **Snap all planes to these gaps** – puts every flap on every plane at the gaps and overlaps in the table.
7. **More section options**:
   - **Camber scale** and **Thickness scale** (1 = as the aerofoil), **Curl (roll about LE)**,
   - **Rotate / scale about** – the point the element turns about (leading edge, 25 % chord, trailing edge),
   - **Apply**, and **Copy this plane's profile to all planes**.
8. **Checks** – a live report: gaps, overlaps, any elements touching, the lowest point and clearance, and rule checks. If something is wrong it says so here.

### 5.4 Moving elements with the mouse (Side view)

- **Click** an element = select it.
- **Drag** = move it. With Snap on, a flap keeps its gap and slides along its slot (see below).
- **Ctrl + drag** = move freely (no snapping) – the flaps behind still follow.
- **Mouse wheel** = change the angle by 0.5° (**Shift**: 0.1°).
- **Ctrl + wheel** = change the chord by 5 mm (**Ctrl+Shift**: 1 mm).
- **Arrow keys** = nudge by 1 mm (**Shift**: 0.1 mm). On a flap with Snap on, **up / down** changes its gap and **left / right** its overlap.
- The main element snaps to a 0.5 mm grid and "catches" the minimum-clearance line.

### 5.5 Snap to fit and the gap between elements ★ NEW

This is the quickest way to arrange the elements: you type the gap once and every flap snaps to it.

![The yellow snap bar](guide/snap_bar.png)

1. **Snap to fit** – ticked = flaps always stay exactly at their gap from the element in front of them. Move, turn or resize anything in front and the flaps behind follow.
2. **Gap between elements** – type the gap in mm (e.g. `12`) and press **Enter**. **Every flap on every plane** snaps to that gap.
3. **Overlap** – how far each flap's leading edge sits in front of the trailing edge ahead of it (mm). Type it and press Enter, or leave it empty to keep each flap's own overlap.
4. **Set for all flaps** – the same as pressing Enter.
5. **A flap** – drag it left or right: it slides along its slot and **the gap stays locked**. The status bar shows the gap and overlap while you drag.
6. **Gap dimension** – the gap is drawn and labelled in the Side view (switch it on or off with **Show ▾ > Gap dimensions**).

What do **gap** and **overlap** mean?

![Gap and overlap](guide/gap_overlap.png)

- **Gap** = the **closest distance** between the flap and the element in front of it, wherever that is.
- **Overlap** = how far the flap's **leading edge** is in front of the main's **trailing edge**, measured along the car (X). 0 = right above it; negative = behind it.

Good to know:

- If the bar is **empty**, your flaps have **different** gaps (the hint says so). Typing a value sets them all the same.
- Different gaps per flap? Use **Section tab > Gap between elements (per flap)**.
- **Ctrl+G** (or **Edit > Gap between elements**) jumps straight to the gap box.
- Snap does nothing on a **single-element** wing – there is no gap. Add a flap first (**Wing tab > Add element**).
- To place something by hand, untick **Snap to fit**, or hold **Ctrl** while dragging.

### 5.6 Measure distances ★ NEW

![Measuring](guide/measure.png)

1. **Measure** – click it (or press **M**) to start measuring. Click it again to go back to editing.
2. **Origin** – the orange cross is the origin (X = 0, Z = 0). For a wing, X = 0 is where the main's leading edge starts and Z = 0 is the **ground**.
3. **Readout** – the box in the top-left corner (and the status bar) shows the numbers:
   - **A:** X, Y and Z of the first point you clicked, measured **from the origin**, and the same point in your **car coordinates** (as set in the Export tab).
   - **B:** the second point.
   - **A → B:** the distance between the two points along X, Y and Z (**dX, dY, dZ**) and the straight **distance**.
4. **The points** – click on or near an outline: the point snaps to the nearest point of an element or the endplate (a click in empty space measures exactly where you clicked).

How to measure:

1. Click **Measure**.
2. Click the first point (A). Read its distance from the origin.
3. Click the second point (B). Read the distance between A and B.
4. A third click starts again.

> **Tip:** you can measure **across planes**: click A, change the plane with **<** / **>**, then click B. dY is the spanwise distance between them. Measure also works in the nose cone's Side view.

### 5.7 Endplate tab

![The Endplate tab](guide/endplate_tab.png)

1. **Enabled** (have an endplate or not) and **Shape** (**Rectangle**, **Raked** or **Custom** = your own corner points).
2. **Front X / Rear X** (where it starts and ends along the car, at the bottom), **Bottom Z (= ride height)** and **Top Z** (mm above the ground). Also **Front / Rear edge rake** (lean of its front and rear edges), **Corner radius**, **Thickness** and **Gap outboard of last profile**.
3. **Apply endplate** – saves the numbers above.
4. **Fit around the profiles** – **Margin ahead of LE**, **Margin behind TE**, **Margin above top**:
   - **Keep fitted while editing** – the endplate re-fits itself after every change (snap to fit),
   - **Auto-fit endplate now** – fits it once.
5. **Plan shape – outwash around the front tyre** – seen from above: **Preset**, **Toe-out angle** (+ = rear outboard) and **Toe pivot**, **Rear curve offset / starts at**, **Front curve offset / ends at** (for an S shape), **Cant (lean) angle**, **Plan section** (constant thickness or aerofoil), **Loft sections exported**, **Run wing tips into the endplate** (the tips end on the endplate's mid-surface – nothing sticks out), **Curves: tip extension past face**; then **Apply plan shape**.
6. **Freeform outline** – **Convert to Custom (editable corner points)**, then tick **Drag corner points in Side view**: drag the orange squares (Snap: 1 mm grid, lines up with the neighbours), **double-click** an edge to add a point, **right-click** a point to delete it.
7. **Footplate** – **Add footplate**, its widths inboard / outboard of the endplate, insets from the endplate's front and rear, thickness; **Apply footplate**.
8. **Ride height** – **Set endplate bottom to** … mm above the ground, then **Move the whole wing** (the whole wing moves up or down).

### 5.8 Export tab – put it on the car and export

![The Export tab](guide/export_tab.png)

1. **Export folder** and **Browse...** – where the files go.
2. **EXPORT FRONT WING** (or REAR WING) – writes everything ticked in **Include** (Ctrl+E).
3. **Placement** – how the wing is placed in your car's CAD coordinates:
   - **Relative to car front** – usual for the front wing,
   - **Relative to rear axle** – usual for the rear wing,
   - **Offsets** – just shift it by X / Y / Z.
4. **Car front point** – the nose tip on the car's centreline, as X, Y, Z in your car CAD: **Car front point X / Y / Z**, **That point above the ground**, **Car axis direction** (does +X point forward or rearward in your CAD?), **Wing front behind car front** (mm, – = ahead of it).
5. **Preview** – the box shows where the wing will end up (X, Y, Z range in car coordinates). Check it before you export.
6. **Include** – what to export: profiles, endplate and footplate outlines, sweep paths, the project file, the section table (.csv), the SolidWorks guide, the `all_curves` folder, the SolidWorks **macro**, the **STEP solid model** (and **STEP: both sides**). Also in the Export tab: **SolidWorks sweep path and guide curves** and **File format** (units mm / m, decimals, delimiter, close blunt TE).

**In SolidWorks:** open a new Part, **Tools > Macro > Run**, choose `Import_to_SolidWorks.swb` from the export folder. Every curve is imported and turned into a sketch, ready for Loft or Sweep. Or just open the **.step** file – the wing is already solid. Help > SolidWorks import steps has the full method.

---

## 6. Aerofoil CFD – see the flow round your aerofoils ★ NEW

This view shows a **2D CFD** of the aerofoil you selected, exactly as you designed it (aerofoil, chord, angle, height above the ground, gaps). It **updates by itself** whenever you change the design or click another element or plane. Open it with the **Aerofoil CFD (2D)** view tab (front and rear wing).

![The Aerofoil CFD view](guide/aero_cfd.png)

1. **Analyse**:
   - **Selected element** – only the element you clicked, on its own,
   - **Whole plane** – all elements of this plane together, so you see how the flaps and slots work with the main plane.
2. **Speed** – the car's speed in m/s (50 m/s = 180 km/h). Press Enter after typing.
3. **Ground effect** – ticked = the road is there (Z = 0), so you see the real ground effect at your ride height. Untick for free air.
4. **Angle change** – a "what if": tilt what you analyse by this many degrees (+ = trailing edge up) **without changing your design**.
5. **Detail** (Fast or High detail), **Colour by** (Speed or Pressure) and **Recalculate** (it recalculates by itself; this forces it).
6. **Result cards**:
   - **Downforce coefficient** and the downforce in **N per metre** of wing span,
   - **Drag coefficient** (an estimate) and the drag in N per metre,
   - **Downforce / drag** (efficiency) and whether the flow is attached or close to stall,
   - **Stall margin** – how many degrees before the aerofoil stalls (Selected element); or **Share of the force** and **Lowest pressure** (Whole plane),
   - **Reynolds number**.
7. **Tabs**: **Flow field**, **Pressure (Cp)**, **Polars**, **Export**, **How it works**.
8. **Flow field** – colours show the air speed (red = faster than the car, blue = slower) or the pressure; the grey lines are streamlines (the path of the air); the orange dot is where the air splits at the front (stagnation point).

**Whole plane** – all the elements together:

![Whole plane](guide/aero_plane.png)

**Pressure (Cp)** – the pressure along each element's surface. Suction is drawn upwards. The space between an element's two lines is what makes its force. The orange dot is the lowest pressure (peak suction).

![Pressure](guide/aero_cp.png)

**Polars** – what happens if you change the angle: downforce against angle (with the stall point) and the drag polar. The orange dot is your design now; the green diamond is the best downforce-to-drag ratio.

![Polars](guide/aero_polars.png)

**Export** tab: **Surface pressure (Cp) table – CSV**, **Polars – CSV**, **Section outline – DXF (R12)**, **Section outline – XYZ curve CSV** (for SolidWorks) and **Flow-field picture – PNG**.

**How to read the numbers:**

- Use them to **compare** choices: aerofoil A or B, 2° more angle, a smaller gap, a lower ride height.
- In **Whole plane** mode the result has no friction or stall (attached flow), so real downforce is lower. A very low pressure peak (Cp below about –6 on a flap) or the warning in orange means the real flow would probably separate there.
- Very close to the ground (h/c below about 0.1), real wings lose downforce; this model doesn't show that.
- For final numbers use the 3D CFD ([CFD](#11-cfd-with-openfoam-3d)) or a wind tunnel.

---

## 7. 3D view and plan view

![The 3D view](guide/view_3d.png)

1. **3D view** tab (the Plan view tab shows the wing from above; click near a plane line there to pick that plane).
2. **The 3D model**:
   - **Middle-drag** or **left-drag** = rotate, **Ctrl+middle-drag** or **right-drag** = pan,
   - **Mouse wheel** or **Shift+drag** = zoom (towards the mouse),
   - **Alt+drag** or **Q / E** = tilt,
   - **Space** = view chooser (front, top, isometric, saved views …), **F** or **double middle-click** = zoom to fit,
   - **Arrow keys** = rotate 15° (Shift: 90°).
3. **Show ▾** – what to draw (e.g. the other parts of the car in grey).

---

## 8. Saving, opening and undo

- **File > Save project** (**Ctrl+S**) saves **everything** – front wing, rear wing, nose cone and CFD settings – in one `.fwd.json` file.
- **File > Open project** (**Ctrl+O**), or drag a `.fwd.json` file onto the window. Old single-wing files still open (as the front wing).
- **Ctrl+Z** undoes and **Ctrl+Y** redoes, across all parts.
- The export also writes the project file, so an export folder always opens back in the app.

---

## 9. Rear wing

Click **Rear wing** (or **Alt+2**). The rear wing has the **same tabs and buttons** as the front wing ([chapter 5](#5-designing-a-wing-front-or-rear-tab-by-tab)), with these differences:

**Wing tab**

- **Preset** has rear-wing presets (1, 2 or 3 elements).
- **General > Rule checks** are switched on for the rear wing:

![Rear wing rules](guide/rear_rules.png)

1. **Max height above ground** (Motorsport UK single seater: 900 mm), **Max overall width** (rear aerofoil: 950 mm), **Max overhang behind rear axle** (1000 mm). Type 0 to switch a check off. The **Checks** box in the Section tab says OK or FAILS for each.
2. **Min ground clearance**.

**Planes, Section, Endplate tabs** – exactly as for the front wing. The yellow **Gap between elements** bar, **Snap**, **Measure** and the **Aerofoil CFD** view all work on the rear wing too. Rear wings normally have big rectangular endplates and no footplate.

**Export tab – placed from the rear axle**

![Rear wing placement](guide/rear_export.png)

1. **Placement** – **Relative to rear axle**.
2. **Rear axle X / Y / Z** – the rear wheel axis on the car centreline, in your car CAD's coordinates.
3. **Axle height above ground** – about the rear tyre radius.
4. **Wing rear behind rear axle** – how far the wing's rear-most point is behind the axle (the overhang).
5. **Take centreline + ground from the car front point** – fills in Y and Z from the car front point (so all parts line up).
6. **Preview** – where the wing ends up, and how far the rear axle is behind the car front point (it warns if that looks wrong).

Then click **EXPORT REAR WING**.

---

## 10. Nose cone

Click **Nose cone** (or **Alt+3**). The nose is built from the **front outline of your chassis** (the bulkhead, seen from the front), stretched forward to a tip.

![The nose cone](guide/nose.png)

**Nose cone tab**

1. **Import DXF / SVG...** – load the chassis front outline from your CAD (a DXF or SVG drawing of the bulkhead seen from the front). Lines, arcs, circles, splines and polylines all work. You can also drag the file onto the window.
2. **Default** – go back to the built-in generic chassis outline (320 × 280 mm).
3. **File units** (Auto, mm, cm, m, inch, px) and **Half profile** (Auto, Mirror – the file has half the outline, No – the file has the full outline): normally leave both on **Auto**. Use them if the size comes out wrong or only half of the outline was drawn.
4. **Rotate drawing** – use this when your DXF/SVG was drawn **sideways or upside down**. Click **⟲ Turn 90° left**, **⟳ Turn 90° right** or **⇅ Upside down**, or pick 0 / 90 / 180 / -90 in the box (or type any angle, e.g. 12.5) and press **Enter**. Positive = anticlockwise, looking at the car from the front. The turn is saved in the project and used again when you re-import, and a half profile is mirrored *after* turning it upright. **Default** sets it back to 0. Check the result in the **Front view** tab.
5. **Overall length** – nose length from the tip to the chassis front face (mm).
6. **Parallel run at the chassis** – a straight part just in front of the chassis (mm, 0 = none).
7. **Chassis profile bottom** (height of the chassis outline's lowest point above the ground) and **Tip height** (how high the tip is).
8. **Apply** – saves the numbers. **Tip onto the car front point** – puts the tip exactly on the car front point used by the wings.
9. **Shape – side and plan view** – for the **Top line (side)**, **Bottom line (side)** and **Width (plan)** choose a shape (**Smooth**, **Elliptical**, **Von Karman (Haack)**, **Power series**, **Straight (conical)**) and move the sliders:
   - **Tip roundness** – 0 = pointed, 1 = round,
   - **Fullness** – 0 = straight run-in, 1 = fills out quickly.
   **Cross-section** (folded): **Tip section squareness** (2 = oval, 6 = almost square) and **Keep chassis shape** (how far forward the chassis shape reaches). **Checks**: length, sizes, lowest point and the gap to the front wing.
10. **Tip handle** (orange circle in the Side view) – drag it to change the **length** and **tip height** together.
11. **Chassis handle** (orange square) – drag it to move the chassis outline up or down.

Snap rounds to whole mm and catches the car front point; hold **Ctrl** to drag freely. **Measure** works here too. The **Front view** tab shows the nose from the front, with the chassis outline.

**Export tab (nose)**

- **Export folder**, **Browse...** and **EXPORT NOSE CONE**.
- **Place in car coordinates** – **Car front point X / Y / Z**, **That point above the ground**, **Chassis face behind the car front point**, **Car axis direction** (shared with the wings), or **X / Y / Z offset**; the preview shows where the nose ends up.
- **File format** – name, units, decimals, delimiter, number of **loft sections** and **points per quarter**.
- **Include** – section curves, guide curves, project file, section table, SolidWorks guide, `all_curves`, macro and the **STEP solid model** (one solid called *NoseCone*).

---

## 11. CFD with OpenFOAM (3D)

The **CFD** part runs a full 3D CFD of your parts (and your car body if you add one) using OpenFOAM inside **WSL Ubuntu** on your own PC.

**One-time setup**

1. Open **PowerShell as administrator**, type `wsl --install -d Ubuntu`, press Enter and restart the PC. Open **Ubuntu** once and make a user name and password.
2. In the app click **CFD**, then **Install OpenFOAM in WSL...** (an Ubuntu window opens and asks for your Ubuntu password).
3. Click **Check WSL / OpenFOAM** – it should show the OpenFOAM version.

![The CFD part](guide/cfd.png)

1. **What to simulate** – tick **Front wing**, **Rear wing** and / or **Nose cone**.
2. **Car body (optional)** – **...** picks a car file (STL, OBJ, PLY, STEP or IGES), **x** removes it; **Car file units**. Export the car without the wings and nose, in the same coordinates as your CAD.
3. **Flow** – **Speed**, **Air density**, **Kinematic viscosity**.
4. **Mesh and solver** – **Mesh** (Coarse, Medium, Fine), **Half car (symmetry plane)**, **Boundary layers**, **Iterations**, **CPU cores** (0 = all).
5. **Aero balance** – **Wheelbase** (used to split the downforce between front and rear axle).
6. **Setup preview** – the tabs on the right: **Setup** (where everything is), **Residuals** and **Forces** (live while it runs), **Results**.

![Running the CFD](guide/cfd_run.png)

1. **Case name** and **Cases folder** – where the run is saved.
2. **WSL distro** (which Ubuntu to use) and **Copy back**: *Forces + logs only*, or *Full results (for ParaView)* to look at the flow in ParaView.
3. **Check WSL / OpenFOAM** and **Install OpenFOAM in WSL...**.
4. **▶ RUN CFD** – starts the run. Watch the residuals and forces live.
5. **■ Stop** – stops it (it saves what it has).
6. **Write case only** (makes the case without running it), **Open case folder**, **Load results...** (open an earlier run).

**Results**: downforce, drag, **SCz**, **SCx**, **L/D** for every part and element, and the **aero balance**. Every run is added to a history so you can compare designs.

---

## 12. AI designer (AI edition only) ★ NEW

The AI edition (`FrontWingDesigner-AI.exe`) has an **AI designer**: you describe the part in words (and photos) and an AI builds it for you, using **your own API key**.

![The AI designer](guide/ai_designer.png)

1. **AI designer** button (top bar, or **Ctrl+I**) – shows the AI panel instead of the controls. It designs the part you are on: **front wing**, **rear wing** or **nose cone**. Click it again to go back.
2. **Back to controls** – the same as clicking the AI designer button again.
3. **AI connection** (fold it away once it is set up):
   - **Provider** – Anthropic (Claude), OpenAI (GPT), Google (Gemini) or any OpenAI-compatible service (OpenRouter, LM Studio, Ollama – then also **Base URL**),
   - **Model** and **List models** (asks the provider which models you can use),
   - **API key**, **Show**, **Remember key on this PC (encrypted)** and **Get an API key** (opens the provider's page).
4. **Examples** – ready-made requests for the part you are on.
5. **Edit current design (off = new)** – ticked = the AI changes your current part and only what you ask; unticked = it designs a new one.
6. **Your request** box and buttons: type what you want (e.g. *"3-element hill-climb front wing, 640 mm half span, 12 mm gaps"*), **Attach photos...** of a wing or nose you like (or drag photos onto the window), **Clear**, then **Generate** (**Ctrl+Enter**). **Cancel** stops it.

When the answer comes:

- The app checks the design (elements touching, below the ground, rule limits, nose touching the front wing) and sends problems back to the AI to fix, up to two times.
- The result is loaded straight into the editor. **Undo AI change** (or **Ctrl+Z**) takes it back.
- **Save JSON as...** saves it as a complete project; **History folder** opens every AI result (each one opens in the app); **New chat** starts a fresh conversation.
- Your **car placement** and **rule limits** are never changed by the AI.

> **Tip:** your key goes only to the provider you chose. **AI > Forget saved API keys** removes saved keys. You pay the provider for what you use.

---

## 13. All mouse and keyboard controls

| Where | What you do | What happens |
|---|---|---|
| Anywhere | **F1** | open this guide |
| Anywhere | **Ctrl+Z** / **Ctrl+Y** | undo / redo |
| Anywhere | **Ctrl+S** / **Ctrl+O** / **Ctrl+E** | save / open / export this part |
| Anywhere | **Alt+1 ... Alt+4** | front wing, rear wing, nose cone, CFD |
| Anywhere | **Ctrl+G** | type the gap between elements |
| Anywhere | **M** | measure on / off |
| Anywhere | **Ctrl+I** | AI designer on / off (AI edition) |
| Side view | click / drag | select / move (Snap: the gap stays locked) |
| Side view | **Ctrl** + drag | move freely |
| Side view | wheel / **Shift**+wheel | angle 0.5° / 0.1° |
| Side view | **Ctrl**+wheel | chord 5 mm (**Ctrl+Shift**: 1 mm) |
| Side view | arrow keys | nudge 1 mm (**Shift**: 0.1 mm) |
| Nose side view | drag circle / square | tip / chassis height |
| 3D view | middle or left drag | rotate |
| 3D view | right drag / **Ctrl**+middle drag | pan |
| 3D view | wheel | zoom to the mouse |
| 3D view | **Space** / **F** | view chooser / zoom to fit |

Drag and drop onto the window: a project (`.fwd.json`), an aerofoil (`.dat`), a chassis outline (`.dxf`, `.svg`) or a car body (`.stl`, `.obj`, `.ply`, `.step`, `.iges`).

---

## 14. Problems and fixes

- **"Snap doesn't do anything"** – Is **Snap to fit** ticked in the yellow bar? Do you have at least two elements? Are you holding **Ctrl** (that moves freely)? Dragging a flap keeps its gap on purpose; to change the gap, type it in the yellow bar and press Enter.
- **The gap box is empty** – your flaps have different gaps. Type a number and press Enter to set them all.
- **"Can't analyse this"** in Aerofoil CFD – part of the section is at or below the ground. Raise the wing or untick **Ground effect**.
- **Windows protected your PC** – click **More info > Run anyway**.
- **WSL / OpenFOAM not found** – do the [one-time setup](#11-cfd-with-openfoam-3d), then click **Check WSL / OpenFOAM**.
- **The exported wing is in the wrong place in SolidWorks** – check **Placement**, the **car front point** and the **Car axis direction** in the Export tab; the preview box shows where it will go.
- **Something went wrong** – press **Ctrl+Z**. Undo works for every change.

---

## Words explained

- **Aerofoil** – the cross-section shape of a wing element.
- **Element** – one aerofoil "blade" of the wing: the **main plane** and the **flaps** behind it.
- **Chord** – the length of an element from its leading edge to its trailing edge.
- **Leading edge (LE)** / **trailing edge (TE)** – the front and back edge of an element.
- **Angle** – how much an element is turned; in this app + = trailing edge up.
- **Camber** – how curved an aerofoil is; **thickness** – how thick (both in % of the chord).
- **Inverted** – upside down, so the wing pushes down (downforce) instead of lifting.
- **Plane** (profile plane) – a slice across the wing at a distance from the centreline.
- **Slot** – the channel between two elements. **Gap** – the closest distance across it. **Overlap** – how far the flap's leading edge is in front of the trailing edge ahead.
- **Endplate** – the vertical plate at the wing tip. **Footplate** – a plate under it.
- **Ride height** – the height of the wing (endplate bottom) above the ground.
- **Downforce** – the force pushing the car down; **drag** – the force holding it back.
- **Cp** (pressure coefficient) – the pressure compared with the air's speed pressure: negative = suction.
- **Stall** – when the air stops following the surface and the force drops.
- **Ground effect** – the extra suction when a wing runs close to the road.
- **CFD** – Computational Fluid Dynamics: calculating the air flow on a computer.
- **SCz / SCx** – downforce / drag coefficient times the frontal reference area (m²).
- **STEP** – a 3D solid file that SolidWorks, Star-CCM+ and most CAD programs open.
- **Origin** – the point where X, Y and Z are all 0.
