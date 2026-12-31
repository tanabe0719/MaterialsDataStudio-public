# Crystal Structure Viewer Manual

Use the viewer to identify neighbours, compare structures and investigate which atoms contribute to a reflection. The examples use a synthetic cubic SrTiO₃ model with a cell edge of 3.90 Å. The values are illustrative.

## Contents

- [1. Open a CIF and set the view](#section-1)
- [2. Atoms, bonds and planes](#section-2)
- [3. Coordination and bond valence sums](#section-3)
- [4. Diffraction and reciprocal space](#section-4)
- [5. Read a structure factor](#section-5)
- [6. First Brillouin zone and linked views](#section-6)
- [7. Compare two structures](#section-7)
- [8. Explore intensity changes](#section-8)
- [9. Export and save](#section-9)

## 1. Open a CIF and set the view

In Materials Analysis, open **Tools → Crystal Structure Viewer**. Drop one or more CIFs onto the window. No measurement is required. Select a model at left. The active row of tabs on the right moves next to the controls. Expand **Structure analysis** below the canvas for the pattern and analysis tables.

![Appearance controls for projection, shading and lighting](screenshots/crystal_en_view.png)

| Action | Effect |
| --- | --- |
| Drag, Shift-drag, wheel | Rotate, pan, zoom |
| Click, Shift-click | Select one atom, extend to four in order |
| Double-click the canvas or press Esc | Clear atom selection |
| Double-click a dataset or press Ctrl+K | Open the active CIF in the editor |
| Right-click the canvas | Choose a view, direction, analysis, copy or export |

Select a direction such as [001] above the canvas. Under **Appearance → Projection · real space**, orthographic projection preserves scale with depth. Perspective enlarges nearer objects. Prefer orthographic views for comparisons. Lighting changes the appearance only. Save a lighting preset for consistent figures.

## 2. Atoms, bonds and planes

1. Under **Structure**, choose ball and stick, polyhedra, space filling or wireframe. Extend the fractional bounds to show neighbouring cells.
2. Under **Styles**, use the eye to toggle visibility and the thumbnail or swatch to edit a style or color. Sectors and transparency show average occupancy. They do not identify particular vacancies.
3. Add an element pair and enter lower and upper distances in Å. A pair can have several ranges. Show a polyhedron independently of its central atom using pair ranges or the nearest N neighbours.
4. Under **Crystal planes**, enter `2 0 0`, then `0 2 0`. Repeat an index to remove it. The plane normal is a reciprocal vector. In a nonorthogonal cell the direct direction [hkl] generally differs from the normal of (hkl).

**Selection** gives a site and fractional coordinates for one atom, distance for two, angle at the middle atom for three and dihedral angle for four. Expand the boundary to pick the intended periodic images.

## 3. Coordination and bond valence sums

### 3.1. Define the neighbours

Pick one central atom. Under **Measure → Coordination**, choose a method and click **Inspect selection**. Only checked rows contribute. Sites with the same label can represent distinct periodic neighbours. Check the symmetry operation and translation in Sym.

![The six periodic oxygen neighbours of Ti and their bond valences](screenshots/crystal_en_coord.png)

- **Cutoff** uses radius r. **Bond ranges** uses enabled element pairs. **Nearest N** sorts by distance. Check that N does not split a shell of equal distances.
- **Voronoi** uses a space partition. **CrystalNN** selects neighbours from the local environment. **Manual** lets you check rows within the search radius. Use **Reset neighbours** to discard overrides.
- **CN** counts included positions. **Mean / σ** describe bond lengths. **DI** is the mean absolute deviation divided by the mean length. Equal distances can still accompany distorted angles.
- **Volume** measures the convex hull of the neighbours. **Off-center** measures the displacement from their centroid. **ECoN** is a one-pass distance-weighted estimate. QE and angle variance are available for qualifying tetrahedral and octahedral environments.

### 3.2. Check a BVS by hand

Enter assumed oxidation states for both the central and neighbouring elements, for example `O=-2, Ti=4, Sr=2`. In this model, selecting Ti and a cutoff of 2.10 Å gives six Ti–O bonds at 1.95 Å.

**Bond valence s = exp[(R₀ − d) / B]**. The length d and the pair parameters R₀ and B are in Å. The s column includes the neighbour occupancy. Contributions from a mixed central site are averaged over its occupied species. BVS sums s over the checked rows.

With R₀ = 1.819 and B = 0.342, each bond contributes about 0.682. Six give about 4.09. Compare this with the magnitude of the assumed oxidation state, 4. The displayed sum is positive for anions too. For a large discrepancy, check the shell, distances, occupancies, assumed charges and parameter source.

- **GH15** identifies tabulated oxide pairs from [Gagné & Hawthorne (2015)](https://doi.org/10.1107/S2052520615016297).
- **OB91 ≈** identifies an estimate for supported non-oxide pairs following [O’Keeffe & Brese (1991)](https://doi.org/10.1021/ja00009a002). Examples are `Ca=2, S=-2` and `Ca=2, H=-1` for a hydride. Signs distinguish cations and anions. The estimate is independent of charge magnitude.
- **N/A** means a missing parameter, missing charge or an unsupported pair such as two like signs. One unavailable contribution among the checked rows makes the sum unavailable. Do not substitute zero or infer an oxidation state from BVS alone.

## 4. Diffraction and reciprocal space

Under **XRD**, select a measurement or import two columns of 2θ and intensity. Check the wavelength and angular range. Click a peak, inspect candidate reflections and compare planes with reciprocal points. Overlapping powder reflections make peak position alone insufficient for identification.

![The hk0 slice and the selected 110 powder reflection](screenshots/crystal_en_rec.png)

Enter three lower and three upper hkl limits. For [uvw], points satisfy hu+kv+lw within the chosen offset and tolerance. The hk0 shortcut gives l=0. Set `0 0 0` with zero offset for the full volume.

**Reciprocal display** adjusts spot size, the minimum fraction of the maximum |F|² in the displayed calculation range, axes and key. Use 0% to examine weak reflections. Selected points and enabled systematic absences bypass this threshold. Squares indicate systematic absences. Hollow circles indicate nearly zero F.

## 5. Read a structure factor

Enter `1 1 0` in **Structure analysis → Structure factor** and confirm. In **XRD → Structure factor**, group by element, site, atom or custom group. For example, use `Ti1=A, O1=B`.

![Complex contributions, resultant vector and interference matrix for 110](screenshots/crystal_en_phasors.png)

### 5.1. Table and complex plane

Sum the atomic amplitudes with their phases. At fractional coordinates x, y, z the phase is 2π(hx+ky+lz). Contributions include occupancy, the X-ray scattering factor and isotropic displacement attenuation. If B is absent the viewer uses B=8π²U, or zero when both are missing.

| Quantity | Interpretation |
| --- | --- |
| Re / Im | Horizontal real and vertical imaginary components. Negative real values point left |
| Magnitude and φ | Arrow length and angle from the real axis. Phase depends on the origin |
| Σ | Vector sum of the complex contributions |
| Intensity term | Squared magnitude of the sum |

In this example Sr and Ti point right. O points left and partly cancels them. Parallel arrows are offset for legibility. Match the numbers in the table with the arrow key and matrix axes.

### 5.2. Interference matrix and powder intensity

Each axis lists the same groups. Each pair contributes **2 Re(Fᵢ Fⱼ*)**. Red means constructive interference, blue destructive. Pale cells have small contributions. Hover to identify a pair and its value. Gray diagonal cells omit self terms. To recover the total intensity term, add the upper triangle once to the sum of individual |Fᵢ|². Including both triangles counts every pair twice.

**d** is the plane spacing, **Q** is 2π/d and **m** is multiplicity. **I(LP × m)** includes the Lorentz-polarization factor and multiplicity for one reflection family. **Powder Σ** is the relative calculated powder intensity including coincident lines. The scales differ. A reflection outside the calculation range may have no powder value.

## 6. First Brillouin zone and linked views

![Direct space beside the first Brillouin zone with link controls](screenshots/crystal_en_zone.png)

The first Brillouin zone consists of points closer to Γ than to any other reciprocal lattice point. Its faces bisect vectors to other lattice points. Centering matters. Weak intensities and screw or glide extinctions do not redefine the zone. The viewer uses g=1/d.

Standalone views offer a*, b* and c*. In **Real + reciprocal** and **Real + B.Z.**, use **Compare** to link rotation, zoom, pan and axis presets independently. Disable linked zoom to enlarge only one pane. The zoom ratio is shared, while the physical scales in Å and Å⁻¹ differ. **XRD → Brillouin zone** controls face color, opacity, edge width, rear faces and Γ.

## 7. Compare two structures

![Side by side comparison of the reference cell with an expanded model](screenshots/crystal_en_align.png)

Select reference A on the left. Choose **Side by side**, then pick a different CIF under **Compare → Structure B**. Align axes and apply a fractional origin shift if required. A custom matrix uses nine integers in row order with determinant ±1. Fractional row vectors transform as xB M + Δ.

Check candidates marked `?`. Supply one-based assignments such as `1=2, 2=1`. Normalized coordinates isolate internal displacement. Absolute coordinates include strain. Differences are B − A. Distance and angle ranks compare sorted distributions rather than tracking particular bonds. Arrow magnification affects the drawing only.

## 8. Explore intensity changes

Choose **Modified** or **Compare** under **Simulation**. Vary independent cell or site parameters in small steps. Sensitivity describes a local change in |F|² for the selected reflection. A large response does not imply a unique fit. Expand a P1 copy to leave special positions. Keep a trial with **Apply as new model**.

When applying cells from Sequential Le Bail, fractional positions remain those of the starting CIF. Changes in displayed distances do not imply refined atomic coordinates.

## 9. Export and save

- **Export figure** and **Copy figure** use the structure canvas. Wait for B to appear before copying a comparison. Both panes appear in one image. The lower analysis table and powder plot are separate. Match the canvas aspect ratio to reduce margins.
- Choose PNG for pixel size, resolution and transparent backgrounds. Use SVG or PDF for vector output. **File → Transparent clipboard** controls the background when copying.
- Select rows for table copy or export. With no selection all filtered rows are used. Table copy and figure copy are independent.
- Wait for previews to finish and save a **.mdsc** session. Treat it as research data because it includes CIF content and display settings. Saving a session leaves the original CIF files unchanged.
