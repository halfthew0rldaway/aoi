#!/usr/bin/env python3
"""
Build the Milan 1981 Memphis Group skin (`public/character/friday_memphis.glb`)
from `public/character/friday_v2.glb` while preserving every mesh name,
parent relationship, animation action, and morph target (shape key) 1:1.

Usage:
  1. Generate seamless Bacterio laminate texture (Pillow):
       bridge/.venv/bin/python scripts/build_memphis_mascot.py --texture-only
  2. Build `friday_memphis.glb` + fallback render + turnaround checks (Blender):
       .blender/blender-headless -b --python scripts/build_memphis_mascot.py
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_GLB = ROOT / "public/character/friday_v2.glb"
OUT_GLB = ROOT / "public/character/friday_memphis.glb"
OUT_FALLBACK = ROOT / "public/character/friday_memphis_fallback.png"
PREVIEW_DIR = Path("/tmp/memphis-preview")
BACTERIO_TEX = PREVIEW_DIR / "bacterio_cream.png"


def generate_bacterio_texture(out_path: Path, size: int = 1536) -> None:
    """Render an authentic Milan 1981 Sottsass Bacterio laminate texture (tileable)."""
    from PIL import Image, ImageDraw

    out_path.parent.mkdir(parents=True, exist_ok=True)
    scale = 2  # 2x supersample for crisp anti-aliased edges
    w = size * scale

    cream = (255, 247, 232, 255)      # #FFF7E8
    ink = (23, 23, 23, 255)           # #171717
    coral = (240, 68, 50, 255)        # #F04432
    cobalt = (49, 91, 234, 255)       # #315BEA
    mustard = (255, 212, 0, 255)      # #FFD400
    teal = (22, 169, 149, 255)        # #16A995

    img = Image.new("RGBA", (w, w), cream)
    draw = ImageDraw.Draw(img)

    rng = random.Random(19810918)  # Memphis Milano Sept 18, 1981 debut

    def draw_rounded_polyline(pts: list[tuple[float, float]], color: tuple[int, int, int, int], width: float) -> None:
        r = width * 0.5
        for ox in (-w, 0, w):
            for oy in (-w, 0, w):
                shifted = [(x + ox, y + oy) for x, y in pts]
                if not any(-80 <= sx <= w + 80 and -80 <= sy <= w + 80 for sx, sy in shifted):
                    continue
                if len(shifted) >= 2:
                    draw.line(shifted, fill=color, width=int(round(width)), joint="curve")
                for sx, sy in shifted:
                    draw.ellipse((sx - r, sy - r, sx + r, sy + r), fill=color)

    def draw_dot(cx: float, cy: float, radius: float, color: tuple[int, int, int, int]) -> None:
        for ox in (-w, 0, w):
            for oy in (-w, 0, w):
                sx, sy = cx + ox, cy + oy
                if -40 <= sx <= w + 40 and -40 <= sy <= w + 40:
                    draw.ellipse((sx - radius, sy - radius, sx + radius, sy + radius), fill=color)

    # Jittered 6x6 grid with bold, smooth S-curve Bacterio squiggles & crisp halftone dots
    grid_n = 6
    cell = w / grid_n
    for gy in range(grid_n):
        for gx in range(grid_n):
            cx = (gx + 0.5 + rng.uniform(-0.26, 0.26)) * cell
            cy = (gy + 0.5 + rng.uniform(-0.26, 0.26)) * cell
            kind = (gx * 3 + gy * 5) % 4

            if kind in (0, 1, 2):
                # Bold smooth S-curve Sottsass Bacterio squiggle
                angle = rng.uniform(0, math.tau)
                seg_len = rng.uniform(36, 52) * scale
                amp = rng.uniform(10, 15) * scale * (1 if (gx + gy) % 2 == 0 else -1)
                pts = []
                for step in range(13):
                    t = (step / 12.0) - 0.5
                    lx = t * seg_len
                    ly = math.sin(t * math.tau * 0.92) * amp
                    rx = lx * math.cos(angle) - ly * math.sin(angle)
                    ry = lx * math.sin(angle) + ly * math.cos(angle)
                    pts.append((cx + rx, cy + ry))
                color = ink if kind != 2 else rng.choice([ink, coral, cobalt])
                draw_rounded_polyline(pts, color, width=rng.uniform(6.5, 8.2) * scale)
            else:
                # Crisp halftone confetti dot
                draw_dot(cx, cy, rng.uniform(8.0, 11.5) * scale, rng.choice([ink, mustard, coral, cobalt, teal]))

    # Secondary crisp dots in alternating quadrants for rhythmic balance
    for gy in range(grid_n):
        for gx in range(grid_n):
            if (gx + gy) % 2 == 0:
                dx = (gx + rng.uniform(0.10, 0.22)) * cell
                dy = (gy + rng.uniform(0.10, 0.22)) * cell
                draw_dot(dx, dy, rng.uniform(4.8, 6.8) * scale, rng.choice([ink, mustard, coral]))

    final = img.resize((size, size), Image.Resampling.LANCZOS).convert("RGB")
    final.save(out_path, format="PNG", optimize=True)
    print(f"Generated Bacterio texture: {out_path} ({out_path.stat().st_size} bytes)")


def srgb_hex(hex_str: str) -> tuple[float, float, float, float]:
    """Convert #RRGGBB sRGB hex to Blender linear RGBA."""
    s = hex_str.lstrip("#")
    r, g, b = (int(s[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def to_lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return (to_lin(r), to_lin(g), to_lin(b), 1.0)


def read_glb_contract(path: Path) -> dict:
    with open(path, "rb") as f:
        f.read(12)
        length, _ = struct.unpack("<II", f.read(8))
        data = json.loads(f.read(length))
    nodes = {}
    for idx, n in enumerate(data.get("nodes", [])):
        nodes[n.get("name", f"node_{idx}")] = n
    return {
        "animations": sorted(a.get("name", "") for a in data.get("animations", [])),
        "node_names": sorted(nodes.keys()),
        "meshes": {m.get("name", ""): m for m in data.get("meshes", [])},
    }


def make_pbr_mat(
    bpy,
    name: str,
    base_hex: str,
    roughness: float = 0.32,
    metallic: float = 0.04,
    coat: float = 0.18,
    emission_hex: str | None = None,
    emission_strength: float = 0.0,
    image_path: Path | None = None,
    uv_scale: float = 1.45,
):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat
    if "Coat Roughness" in bsdf.inputs:
        bsdf.inputs["Coat Roughness"].default_value = 0.12

    if image_path is not None:
        img = bpy.data.images.load(str(image_path), check_existing=True)
        img.colorspace_settings.name = "sRGB"
        img.pack()

        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        tex.extension = "REPEAT"

        uv = nt.nodes.new("ShaderNodeTexCoord")
        mapping = nt.nodes.new("ShaderNodeMapping")
        mapping.inputs["Scale"].default_value = (uv_scale, uv_scale, uv_scale)
        nt.links.new(uv.outputs["UV"], mapping.inputs["Vector"])
        nt.links.new(mapping.outputs["Vector"], tex.inputs["Vector"])
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = srgb_hex(base_hex)

    if emission_hex and emission_strength > 0:
        bsdf.inputs["Emission Color"].default_value = srgb_hex(emission_hex)
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    else:
        bsdf.inputs["Emission Strength"].default_value = 0.0

    return mat


def assign_material(obj, mat) -> None:
    obj.data.materials.clear()
    obj.data.materials.append(mat)


def inspect_scene_state(bpy) -> dict:
    state = {}
    for obj in bpy.data.objects:
        if obj.type == "MESH":
            sk = [k.name for k in obj.data.shape_keys.key_blocks] if obj.data.shape_keys else []
            state[obj.name] = {
                "parent": obj.parent.name if obj.parent else None,
                "shape_keys": sk,
                "verts": len(obj.data.vertices),
            }
    return state


def render_preview_views(bpy, fallback_out: Path = OUT_FALLBACK, preview_prefix: str = "memphis") -> None:
    """Render clean denoised HD previews for visual QA and fallback."""
    scene = bpy.context.scene
    avail_engines = [e.identifier for e in scene.render.bl_rna.properties["engine"].enum_items]
    if "CYCLES" in avail_engines:
        scene.render.engine = "CYCLES"
        scene.cycles.samples = 48
        scene.cycles.use_denoising = True
        if hasattr(scene.cycles, "denoiser"):
            scene.cycles.denoiser = "OPENIMAGEDENOISE"
        scene.cycles.max_bounces = 6
        scene.cycles.glossy_bounces = 3
    else:
        scene.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in avail_engines else "BLENDER_EEVEE"
        if hasattr(scene, "eevee"):
            scene.eevee.taa_render_samples = 128

    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.view_settings.view_transform = "AgX" if "AgX" in [
        i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items
    ] else "Standard"

    # Clear existing lights/cameras
    for obj in list(bpy.data.objects):
        if obj.type in ("LIGHT", "CAMERA"):
            bpy.data.objects.remove(obj, do_unlink=True)

    # Studio 3-point lighting matching Three.js FridayCharacterCanvas
    def add_sun(name: str, loc: tuple[float, float, float], rot_deg: tuple[float, float, float], energy: float, color_hex: str):
        ldata = bpy.data.lights.new(name=name, type="AREA")
        ldata.energy = energy
        ldata.size = 4.0
        ldata.color = srgb_hex(color_hex)[:3]
        lobj = bpy.data.objects.new(name, ldata)
        lobj.location = loc
        lobj.rotation_euler = tuple(math.radians(a) for a in rot_deg)
        scene.collection.objects.link(lobj)

    add_sun("KeyLight", (2.8, -3.8, 2.8), (62, 0, 34), 480.0, "#FFF7E8")
    add_sun("FillLight", (-3.2, -2.8, 1.4), (72, 0, -48), 220.0, "#EBF3FF")
    add_sun("RimLight", (0.4, 3.4, 2.5), (120, 0, 0), 320.0, "#FFE596")
    add_sun("BounceLight", (0.0, -2.2, -2.8), (-42, 0, 0), 150.0, "#FFF7E8")

    cam_data = bpy.data.cameras.new("PreviewCam")
    cam_data.lens_unit = "FOV"
    cam_data.angle = math.radians(34.0)
    cam_obj = bpy.data.objects.new("PreviewCam", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    from mathutils import Vector

    def aim_camera(pos: tuple[float, float, float], target: tuple[float, float, float] = (0.0, 0.0, 0.02)) -> None:
        cam_obj.location = pos
        direction = Vector(target) - cam_obj.location
        cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()

    # 1. Crisp HD 1024x1024 fallback asset matching FridayCharacterCanvas front framing
    scene.render.resolution_x = 1024
    scene.render.resolution_y = 1024
    aim_camera((0.0, -5.55, 0.08))
    scene.render.filepath = str(fallback_out)
    bpy.ops.render.render(write_still=True)

    if preview_prefix:
        # 2. Front check & 3/4 turnaround at 800x800
        scene.render.resolution_x = 800
        scene.render.resolution_y = 800
        scene.render.filepath = str(PREVIEW_DIR / f"{preview_prefix}_front.png")
        bpy.ops.render.render(write_still=True)

        aim_camera((3.3, -4.4, 1.05))
        scene.render.filepath = str(PREVIEW_DIR / f"{preview_prefix}_3q.png")
        bpy.ops.render.render(write_still=True)


def run_blender_build() -> None:
    import bpy

    if not BACTERIO_TEX.exists():
        raise FileNotFoundError(
            f"Missing {BACTERIO_TEX}; run with --texture-only first using bridge/.venv/bin/python"
        )

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(SRC_GLB))

    baseline_scene = inspect_scene_state(bpy)
    baseline_contract = read_glb_contract(SRC_GLB)

    # UV unwrap ONLY Friday_Head (zero shape keys) cleanly for crisp Bacterio laminate
    head = bpy.data.objects["Friday_Head"]
    bpy.ops.object.select_all(action="DESELECT")
    head.select_set(True)
    bpy.context.view_layer.objects.active = head
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.cube_project(cube_size=2.2, correct_aspect=True, clip_to_bounds=False, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode="OBJECT")

    # Build Milan 1981 Memphis Group Materials
    m_cream_bacterio = make_pbr_mat(
        bpy, "Memphis_CreamBacterio", "#FFF7E8", roughness=0.36, metallic=0.0, coat=0.14, image_path=BACTERIO_TEX, uv_scale=1.25
    )
    m_cream_solid = make_pbr_mat(bpy, "Memphis_WarmCream", "#FFF7E8", roughness=0.34, metallic=0.0, coat=0.16)
    m_ink = make_pbr_mat(bpy, "Memphis_DeepInk", "#171717", roughness=0.34, metallic=0.10, coat=0.18)
    m_visor = make_pbr_mat(bpy, "Memphis_AubergineVisor", "#120F16", roughness=0.06, metallic=0.05, coat=0.94)
    m_mustard = make_pbr_mat(bpy, "Memphis_MustardYellow", "#FFD400", roughness=0.24, metallic=0.04, coat=0.28)
    m_coral = make_pbr_mat(bpy, "Memphis_CoralRed", "#F04432", roughness=0.30, metallic=0.04, coat=0.22)
    m_cobalt = make_pbr_mat(bpy, "Memphis_CobaltBlue", "#315BEA", roughness=0.30, metallic=0.04, coat=0.22)
    m_teal = make_pbr_mat(bpy, "Memphis_Teal", "#16A995", roughness=0.30, metallic=0.04, coat=0.20)

    # Emitters & Visor Optics
    m_mustard_emit = make_pbr_mat(
        bpy, "Memphis_MustardEmitter", "#FFD400", roughness=0.18, metallic=0.2, coat=0.0, emission_hex="#FFD400", emission_strength=1.2
    )
    m_teal_emit = make_pbr_mat(
        bpy, "Memphis_TealEmitter", "#16A995", roughness=0.18, metallic=0.2, coat=0.0, emission_hex="#25B8A3", emission_strength=1.2
    )
    m_optic_teal = make_pbr_mat(
        bpy, "Memphis_OpticTeal", "#16A995", roughness=0.10, metallic=0.0, coat=0.55, emission_hex="#25B8A3", emission_strength=1.45
    )
    m_optic_core = make_pbr_mat(
        bpy, "Memphis_OpticMintCore", "#D8F5E8", roughness=0.08, metallic=0.0, coat=0.0, emission_hex="#EBFBF4", emission_strength=2.2
    )
    m_brow_mustard = make_pbr_mat(
        bpy, "Memphis_BrowMustard", "#FFD400", roughness=0.20, metallic=0.15, coat=0.0, emission_hex="#FFD400", emission_strength=0.95
    )
    m_voice_mint = make_pbr_mat(
        bpy, "Memphis_VoiceMint", "#A9DCC8", roughness=0.14, metallic=0.0, coat=0.0, emission_hex="#A9DCC8", emission_strength=1.35
    )
    m_blush_coral = make_pbr_mat(
        bpy, "Memphis_BlushCoral", "#F04432", roughness=0.25, metallic=0.0, coat=0.0, emission_hex="#F04432", emission_strength=1.1
    )

    assignments = {
        "Friday_Head": m_cream_bacterio,
        "Visor_Bezel": m_ink,
        "Visor_Glass": m_visor,
        "Head_ChinChassis": m_mustard,
        "EarPod_L": m_coral,
        "EarPod_R": m_cobalt,
        "EarRing_L": m_ink,
        "EarRing_R": m_ink,
        "EarCore_L": m_mustard_emit,
        "EarCore_R": m_teal_emit,
        "Antenna_Base": m_ink,
        "Antenna_Fin": m_coral,
        "Antenna_Tip": m_mustard_emit,
        "Hand_L": m_teal,
        "Hand_R": m_teal,
        "HandThumb_L": m_cream_solid,
        "HandThumb_R": m_cream_solid,
        "HandCore_L": m_ink,
        "HandCore_R": m_ink,
        "HandEmitter_L": m_mustard_emit,
        "HandEmitter_R": m_mustard_emit,
        "Eye_L": m_optic_teal,
        "Eye_R": m_optic_teal,
        "EyeCore_L": m_optic_core,
        "EyeCore_R": m_optic_core,
        "Brow_L": m_brow_mustard,
        "Brow_R": m_brow_mustard,
        "Mouth": m_voice_mint,
        "CheekBlush_L": m_blush_coral,
        "CheekBlush_R": m_blush_coral,
    }

    for obj_name, mat in assignments.items():
        if obj_name not in bpy.data.objects:
            raise KeyError(f"Expected object missing: {obj_name}")
        assign_material(bpy.data.objects[obj_name], mat)

    # Remove unused imported classic materials so exported GLB stays lean
    for m in list(bpy.data.materials):
        if m.users == 0:
            bpy.data.materials.remove(m)

    # Verify structural parity BEFORE export
    after_scene = inspect_scene_state(bpy)
    if after_scene != baseline_scene:
        raise AssertionError("Scene hierarchy / vertices / shape keys drifted from friday_v2.glb!")

    # Export GLB preserving exact NLA tracks, shape keys, and node names
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.export_scene.gltf(
        filepath=str(OUT_GLB),
        export_format="GLB",
        export_texcoords=True,
        export_normals=True,
        export_materials="EXPORT",
        export_image_format="AUTO",
        export_animations=True,
        export_nla_strips=True,
        export_morph=True,
        export_morph_normal=True,
        export_yup=True,
    )

    out_contract = read_glb_contract(OUT_GLB)
    assert out_contract["node_names"] == baseline_contract["node_names"], (
        f"Node mismatch: {out_contract['node_names']} vs {baseline_contract['node_names']}"
    )
    assert out_contract["animations"] == baseline_contract["animations"], (
        f"Animation mismatch: {out_contract['animations']} vs {baseline_contract['animations']}"
    )
    print(f"Verified & exported {OUT_GLB} ({OUT_GLB.stat().st_size} bytes), nodes={len(out_contract['node_names'])}, anims={out_contract['animations']}")

    render_preview_views(bpy, fallback_out=OUT_FALLBACK, preview_prefix="memphis")
    print(f"Rendered preview images to {PREVIEW_DIR} and {OUT_FALLBACK}")


def render_classic_hd_fallback() -> None:
    """Re-render crisp HD 1024x1024 fallback from untouched classic friday_v2.glb."""
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(SRC_GLB))
    classic_fallback = ROOT / "public/character/friday_fallback.png"
    render_preview_views(bpy, fallback_out=classic_fallback, preview_prefix="classic")
    print(f"Rendered classic HD fallback to {classic_fallback}")


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    parser = argparse.ArgumentParser()
    parser.add_argument("--texture-only", action="store_true")
    parser.add_argument("--classic-fallback", action="store_true")
    args, _ = parser.parse_known_args(argv)

    if args.texture_only:
        generate_bacterio_texture(BACTERIO_TEX)
        return

    if args.classic_fallback:
        render_classic_hd_fallback()
        return

    import bpy
    run_blender_build()


if __name__ == "__main__":
    main()
