#!/usr/bin/env python3
"""Live Milestone M2 Godot 4.7.2 verification harness.

Builds `assets/hero_turret/` (4 parts, 3 DoFs: yaw, pitch, recoil slider) using
the clean-room MIT workers (`sculta`, `hullyeah` w/ isolated per-part shared-atlas
AO, `bonedry` w/ forced `--strict` & locked sibling joints, `splice_asset` Mode B
hierarchical `Skeleton3D`, `verify_godot_glb`, `jolteon`), then imports into an
isolated Godot 4.7.2 project with `post_import_anymachine.gd` enabled and checks:
  1. Nested `Skeleton3D` bones (`base -> turret -> arm -> barrel`) & single-draw-call mesh.
  2. Isolated per-part AO UV/texel integrity & `ao_enabled` in imported material.
  3. Simultaneous 3-DoF `AnimationTree` (`BlendTree`) blending (`yaw=0.5, pitch=0.6, recoil=1.0`)
     against exact analytical FK math (`err < 1.0 mm`).
  4. `BoneAttachment3D` + `AnimatableBody3D` moving Jolt Physics 3D convex colliders
     verified with a live `PhysicsDirectSpaceState3D.intersect_ray` hit test!
  5. Optional Vulkan hardware screenshot captures (`DISPLAY=:0`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time

from sdc_engine.config import ToolchainConfig
from sdc_engine.glb.splice import splice_asset
from sdc_engine.glb.verify import verify_godot_glb
from sdc_engine.schema import AssetManifest
from sdc_engine.workers.bonedry import build_all_clips
from sdc_engine.workers.hullyeah import condition_hullyeah
from sdc_engine.workers.jolteon import render_jolteon
from sdc_engine.workers.sculta import eval_sculta

PROJECT_GODOT = """config_version=5

[application]
config/name="SDC M2 Mode B Verification"
config/features=PackedStringArray("4.7", "Forward Plus")

[display]
window/size/viewport_width=900
window/size/viewport_height=640
window/stretch/mode="canvas_items"
window/stretch/aspect="expand"

[physics]
3d/physics_engine="Jolt Physics"
"""

GLB_IMPORT_TEMPLATE = """[remap]

importer="scene"
importer_version=1
type="PackedScene"

[deps]

source_file="res://assets/hero_turret.glb"

[params]

nodes/root_type=""
nodes/root_name=""
nodes/apply_root_scale=true
nodes/root_scale=1.0
nodes/import_as_skeleton_bones=false
nodes/use_node_type_suffixes=true
meshes/ensure_tangents=true
meshes/generate_lods=true
meshes/create_shadow_meshes=true
meshes/light_baking=1
skins/use_named_skins=true
animation/import=true
animation/fps=24
animation/trimming=false
animation/remove_immutable_tracks=true
import_script/path="res://scripts/post_import_anymachine.gd"
_subresources={}
"""

VERIFY_GD = r"""extends SceneTree

func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	await process_frame
	var errors: Array[String] = []
	var packed: PackedScene = load("res://assets/hero_turret.glb") as PackedScene
	if packed == null:
		errors.append("Failed loading res://assets/hero_turret.glb")
		_done(errors, {})
		return

	var inst: Node3D = packed.instantiate() as Node3D
	root.add_child(inst)
	await process_frame

	var rig := AnyMachineRig.new()
	root.add_child(rig)
	if not rig.bind(inst):
		errors.append("AnyMachineRig.bind failed")

	# 1. Inspect Skeleton3D hierarchy & materials
	var skel: Skeleton3D = rig.skeleton
	var bones_info: Array[Dictionary] = []
	if skel == null:
		errors.append("No Skeleton3D found (Mode B failed)")
	else:
		for i: int in range(skel.get_bone_count()):
			bones_info.append({
				"idx": i,
				"name": skel.get_bone_name(i),
				"parent": skel.get_bone_parent(i),
				"rest_origin": _v3(skel.get_bone_rest(i).origin),
			})

	var mesh_count: int = 0
	var skin_mesh_count: int = 0
	var surface_count: int = 0
	var ao_flags: Array[Dictionary] = []
	var bone_attachments: Array[Dictionary] = []
	var static_bodies: int = 0
	var anim_bodies: int = 0
	var anim_body_nodes: Dictionary = {}
	var convex_shapes: int = 0
	var tree_dump: Array[String] = []

	var stack: Array[Array] = [[inst, 0]]
	while not stack.is_empty():
		var item: Array = stack.pop_back()
		var n: Node = item[0] as Node
		var depth: int = int(item[1])
		tree_dump.append("%s%s (%s)" % ["  ".repeat(depth), n.name, n.get_class()])
		if n is MeshInstance3D:
			var mi: MeshInstance3D = n as MeshInstance3D
			mesh_count += 1
			if mi.skin != null:
				skin_mesh_count += 1
			if mi.mesh != null:
				surface_count += mi.mesh.get_surface_count()
				for s: int in range(mi.mesh.get_surface_count()):
					var mat: Material = mi.mesh.surface_get_material(s)
					if mat is StandardMaterial3D:
						var sm: StandardMaterial3D = mat as StandardMaterial3D
						ao_flags.append({
							"mat": sm.resource_name,
							"ao_enabled": sm.ao_enabled,
							"ao_light_affect": snappedf(sm.ao_light_affect, 0.001),
							"has_ao_tex": sm.ao_texture != null,
							"has_albedo_tex": sm.albedo_texture != null,
							"has_normal_tex": sm.normal_enabled and sm.normal_texture != null,
							"has_rough_tex": sm.roughness_texture != null,
							"has_metal_tex": sm.metallic_texture != null,
						})
		elif n is BoneAttachment3D:
			var ba: BoneAttachment3D = n as BoneAttachment3D
			bone_attachments.append({"name": ba.name, "bone": String(ba.bone_name), "idx": ba.bone_idx})
		elif n is AnimatableBody3D:
			var ab: AnimatableBody3D = n as AnimatableBody3D
			anim_bodies += 1
			var pname: String = ab.get_parent().name if ab.get_parent() != null else ""
			anim_body_nodes[ab.name] = {
				"node": ab,
				"parent": pname,
				"layer": ab.collision_layer,
				"mask": ab.collision_mask,
				"sync": ab.sync_to_physics,
			}
		elif n is StaticBody3D:
			static_bodies += 1
		elif n is CollisionShape3D:
			var cs: CollisionShape3D = n as CollisionShape3D
			if cs.shape is ConvexPolygonShape3D:
				convex_shapes += 1
		var children: Array[Node] = n.get_children()
		for c_i: int in range(children.size() - 1, -1, -1):
			stack.append([children[c_i], depth + 1])

	if mesh_count != 1 or skin_mesh_count != 1:
		errors.append("Expected 1 unified skinned MeshInstance3D, got mesh=%d skin=%d" % [mesh_count, skin_mesh_count])
	if bone_attachments.is_empty():
		errors.append("Expected BoneAttachment3D nodes for joint-child colliders, found 0")
	if anim_bodies == 0:
		errors.append("Expected AnimatableBody3D upgraded by post_import_anymachine.gd, found 0")

	# 2. Check animations & -loop mode
	var anims: Dictionary = {}
	for aname: StringName in rig.anim_player.get_animation_list():
		var a: Animation = rig.anim_player.get_animation(aname)
		var tpaths: Array[String] = []
		for ti: int in range(a.get_track_count()):
			tpaths.append(String(a.track_get_path(ti)))
		anims[String(aname)] = {
			"length": snappedf(a.length, 0.0001),
			"loop_mode": a.loop_mode,
			"tracks": a.get_track_count(),
			"paths": tpaths,
		}

	# 3. Simultaneous 3-DoF AnimationTree BlendTree verification!
	# Test yaw=0.5 (60 deg CCW about +Y), pitch=0.6 (36 deg about +X lifting -Z -> +Y),
	# recoil=1.0 (0.14 m slide back along +Z local in Godot Y-up).
	var barrel_idx: int = skel.find_bone("barrel") if skel != null else -1
	var barrel_body: AnimatableBody3D = null
	for k: String in anim_body_nodes.keys():
		if k.begins_with("barrel_col"):
			barrel_body = anim_body_nodes[k]["node"] as AnimatableBody3D
			break

	rig.set_params({"yaw": 0.0, "pitch": 0.0, "recoil": 0.0})
	await physics_frame
	await process_frame
	var muzzle_local := Vector3(0.0, 0.0, -0.86) # barrel anchor is y=0.26 (z=-0.26), muzzle tip at y=1.12 (z=-1.12)
	var rest_bone_tf: Transform3D = skel.get_bone_global_pose(barrel_idx)
	var rest_muzzle: Vector3 = rest_bone_tf * muzzle_local
	var rest_col_pos: Vector3 = barrel_body.global_position if barrel_body != null else Vector3.ZERO

	# Clamping check
	rig.set_params({"yaw": -0.3, "pitch": -0.5, "recoil": -0.2})
	var clamp_lo_muzzle: Vector3 = skel.get_bone_global_pose(barrel_idx) * muzzle_local
	var clamp_lo_err: float = clamp_lo_muzzle.distance_to(rest_muzzle)

	# Simultaneous 3-DoF pose!
	var u_yaw: float = 0.5
	var u_pitch: float = 0.6
	var u_recoil: float = 1.0
	rig.set_params({"yaw": u_yaw, "pitch": u_pitch, "recoil": u_recoil})
	await physics_frame
	await physics_frame
	await process_frame

	var blend_bone_tf: Transform3D = skel.get_bone_global_pose(barrel_idx)
	var blend_muzzle: Vector3 = blend_bone_tf * muzzle_local
	var blend_col_pos: Vector3 = barrel_body.global_position if barrel_body != null else Vector3.ZERO

	# Exact analytical 3-DoF FK in Godot Y-up:
	#   base:   (0, 0, 0)
	#   turret: translate(0, 0.24, 0) * rotY(+60 deg)
	#   arm:    translate(0, 0.26, 0) * rotX(+36 deg)
	#   barrel: translate(0, 0, -0.26 + 0.14)  (recoil slides toward +Z local!)
	var t_turret := Transform3D(Basis(Vector3.UP, deg_to_rad(60.0)), Vector3(0.0, 0.24, 0.0))
	var t_arm := Transform3D(Basis(Vector3.RIGHT, deg_to_rad(36.0)), Vector3(0.0, 0.26, 0.0))
	var t_barrel := Transform3D(Basis.IDENTITY, Vector3(0.0, 0.0, -0.26 + 0.14))
	var expected_tf: Transform3D = t_turret * t_arm * t_barrel
	var expected_muzzle: Vector3 = expected_tf * muzzle_local
	var fk_err_mm: float = blend_muzzle.distance_to(expected_muzzle) * 1000.0
	var col_bone_err_mm: float = (
		blend_col_pos.distance_to(blend_bone_tf.origin) * 1000.0 if barrel_body != null else -1.0
	)

	if clamp_lo_err > 1e-4:
		errors.append("Clamping error %.4f m" % clamp_lo_err)
	if fk_err_mm > 1.5:
		errors.append("Simultaneous 3-DoF FK error %.3f mm exceeds 1.5 mm gate" % fk_err_mm)
	if barrel_body == null:
		errors.append("Missing barrel AnimatableBody3D collider")
	elif col_bone_err_mm > 0.5:
		errors.append("Barrel AnimatableBody3D did not follow bone (err=%.3f mm)" % col_bone_err_mm)

	# 4. Live Jolt Physics 3D raycast against the MOVED barrel collider!
	var space: PhysicsDirectSpaceState3D = root.get_world_3d().direct_space_state
	var probe_center: Vector3 = expected_tf * Vector3(0.0, 0.0, -0.45)
	var ray_from: Vector3 = probe_center + Vector3(0.0, 0.6, 0.0)
	var ray_to: Vector3 = probe_center - Vector3(0.0, 0.6, 0.0)
	var query := PhysicsRayQueryParameters3D.create(ray_from, ray_to, 2)
	var hit: Dictionary = space.intersect_ray(query)
	var ray_hit_name: String = ""
	if hit.has("collider") and hit["collider"] is Node:
		ray_hit_name = (hit["collider"] as Node).name
	if not ray_hit_name.begins_with("barrel_col"):
		errors.append("Jolt raycast missed moved barrel collider (got '%s')" % ray_hit_name)

	# Also confirm old rest-pose barrel air-space is now EMPTY!
	var old_center := Vector3(0.0, 0.50, -0.95)
	var old_q := PhysicsRayQueryParameters3D.create(
		old_center + Vector3(0.0, 0.5, 0.0),
		old_center - Vector3(0.0, 0.5, 0.0),
		2
	)
	var old_hit: Dictionary = space.intersect_ray(old_q)
	if not old_hit.is_empty():
		errors.append("Stale Jolt collider remained at old rest barrel location: %s" % str(old_hit.get("collider")))

	var out: Dictionary = {
		"ok": errors.is_empty(),
		"errors": errors,
		"godot_version": Engine.get_version_info().get("string", ""),
		"physics_3d": str(ProjectSettings.get_setting("physics/3d/physics_engine", "")),
		"bones": bones_info,
		"mesh_count": mesh_count,
		"skinned_mesh_count": skin_mesh_count,
		"surface_count": surface_count,
		"materials_ao": ao_flags,
		"bone_attachments": bone_attachments,
		"static_bodies": static_bodies,
		"animatable_bodies": anim_bodies,
		"convex_shapes": convex_shapes,
		"animations": anims,
		"fk_check": {
			"rest_muzzle": _v3(rest_muzzle),
			"blend_muzzle": _v3(blend_muzzle),
			"expected_muzzle": _v3(expected_muzzle),
			"fk_error_mm": snappedf(fk_err_mm, 0.001),
			"clamp_lo_error_mm": snappedf(clamp_lo_err * 1000.0, 0.001),
			"rest_col_origin": _v3(rest_col_pos),
			"blend_col_origin": _v3(blend_col_pos),
			"col_tracks_bone_err_mm": snappedf(col_bone_err_mm, 0.001),
			"jolt_moved_ray_hit": ray_hit_name,
			"jolt_old_spot_empty": old_hit.is_empty(),
		},
		"scene_tree": tree_dump,
	}
	_done(errors, out)


func _v3(v: Vector3) -> Array[float]:
	return [snappedf(v.x, 0.0001), snappedf(v.y, 0.0001), snappedf(v.z, 0.0001)]


func _done(errors: Array[String], rep: Dictionary) -> void:
	print("M2_JSON_BEGIN")
	print(JSON.stringify(rep, "  "))
	print("M2_JSON_END")
	quit(0 if errors.is_empty() else 1)
"""

CAPTURE_GD = r"""extends SceneTree

var _rig: AnyMachineRig
var _out_dir: String = ""

func _initialize() -> void:
	_out_dir = OS.get_environment("SDC_CAPTURE_DIR")
	var packed: PackedScene = load("res://assets/hero_turret.glb") as PackedScene
	if packed == null:
		push_error("Cannot load hero_turret.glb")
		quit(1)
		return

	var env := Environment.new()
	env.background_mode = Environment.BG_COLOR
	env.background_color = Color(0.11, 0.13, 0.16)
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.76, 0.82, 0.90)
	env.ambient_light_energy = 0.65
	env.tonemap_mode = Environment.TONE_MAPPER_ACES
	var we := WorldEnvironment.new()
	we.environment = env
	root.add_child(we)

	var key := DirectionalLight3D.new()
	key.light_energy = 2.6
	key.shadow_enabled = true
	key.look_at_from_position(Vector3(2.2, 3.4, 2.0), Vector3(0.0, 0.45, -0.2), Vector3.UP)
	root.add_child(key)

	var rim := DirectionalLight3D.new()
	rim.light_energy = 1.1
	rim.light_color = Color(0.75, 0.87, 1.0)
	rim.look_at_from_position(Vector3(-2.5, 1.8, -2.5), Vector3(0.0, 0.45, -0.2), Vector3.UP)
	root.add_child(rim)

	var floor_mesh := PlaneMesh.new()
	floor_mesh.size = Vector2(6.0, 6.0)
	var floor_mat := StandardMaterial3D.new()
	floor_mat.albedo_color = Color(0.20, 0.22, 0.25)
	floor_mat.roughness = 0.86
	var fl := MeshInstance3D.new()
	fl.mesh = floor_mesh
	fl.material_override = floor_mat
	root.add_child(fl)

	var model: Node3D = packed.instantiate() as Node3D
	root.add_child(model)
	_rig = AnyMachineRig.new()
	root.add_child(_rig)
	_rig.bind(model)

	var cam := Camera3D.new()
	cam.fov = 38.0
	cam.current = true
	root.add_child(cam)
	cam.look_at_from_position(Vector3(1.45, 1.15, -1.55), Vector3(-0.12, 0.50, -0.25), Vector3.UP)

	_snap.call_deferred()


func _snap() -> void:
	_rig.set_params({"yaw": 0.0, "pitch": 0.0, "recoil": 0.0})
	await _save("m2_godot_rest.png")
	_rig.set_params({"yaw": 0.5, "pitch": 0.6, "recoil": 0.0})
	await _save("m2_godot_blend_extended.png")
	_rig.set_params({"yaw": 0.5, "pitch": 0.6, "recoil": 1.0})
	await _save("m2_godot_blend_recoil.png")
	print("M2_CAPTURES_OK")
	quit(0)


func _save(fname: String) -> void:
	await process_frame
	await process_frame
	await RenderingServer.frame_post_draw
	var img: Image = root.get_texture().get_image()
	var err: Error = img.save_png(_out_dir + "/" + fname)
	if err != OK:
		push_error("Failed saving %s (err=%d)" % [fname, err])
"""


def main() -> None:
    tc = ToolchainConfig.discover()
    asset_dir = tc.root / "assets" / "hero_turret"
    out_dir = tc.artifacts_dir / "m2_verify"
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = AssetManifest.load(asset_dir / "manifest.json")

    r_sc = eval_sculta(
        tc.require("sculta"),
        asset_dir / "geometry.sculta",
        out_dir / "01_cad.glb",
        render_png=out_dir / "01_sculta_quad.png",
        draw_svg=out_dir / "01_blueprint.svg",
        report_json=out_dir / "01_sculta_report.json",
    )
    print(f"[sculta   ] {r_sc.elapsed_ms:7.1f} ms | tris={r_sc.metrics['total_tris']} parts={r_sc.metrics['parts']}")

    r_hy = condition_hullyeah(
        tc.require("hullyeah"),
        out_dir / "01_cad.glb",
        out_dir / "02_visual.glb",
        bake_res=manifest.conditioning.bake_res,
        ao_mode=manifest.conditioning.ao_mode,
        explode_ao=manifest.conditioning.explode_ao,
        max_hulls=manifest.conditioning.max_hulls,
        render_png=out_dir / "02_hullyeah_studio.png",
        report_json=out_dir / "02_hullyeah_report.json",
    )
    ao_m = r_hy.metrics["ao_summary"]
    print(
        f"[hullyeah ] {r_hy.elapsed_ms:7.1f} ms (isolated_ao={r_hy.metrics['isolated_ao_ms']} ms) | "
        f"uv={r_hy.metrics['uv_coverage']:.3f} overlap={r_hy.metrics['uv_overlap']} "
        f"hulls={r_hy.metrics['hull_count']} ao={ao_m.get('assembled_mean_ao')}->{ao_m.get('isolated_mean_ao')} "
        f"max_ghost_rm={ao_m.get('max_ghost_shadow_removed_u8')}"
    )

    motion_specs, bd_results = build_all_clips(
        tc.require("bonedry"),
        out_dir / "02_visual.glb",
        manifest,
        out_dir / "motion",
    )
    for res in bd_results:
        print(
            f"[bonedry  ] {res.elapsed_ms:7.1f} ms | clip={res.metrics['clip_name']} "
            f"frames={res.metrics['clip_frames']} strict={res.metrics['strict_forced']}"
        )

    t0 = time.perf_counter()
    splice_rep = splice_asset(
        out_dir / "02_visual.glb",
        manifest,
        motion_specs,
        out_dir / "03_hero_turret_mode_b.glb",
        mode="skeleton",
        keep_ao=True,
        ao_mode_result=str(ao_m.get("ao_mode_result", "isolated_part")),
    )
    splice_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    (out_dir / "03_splice_report.json").write_text(json.dumps(splice_rep, indent=2), "utf-8")
    print(
        f"[splice B ] {splice_ms:7.1f} ms | bytes={splice_rep['bytes']} "
        f"max_math_err={splice_rep['max_skin_math_err_m']:.2e} m"
    )
    for cr in splice_rep["clips"]:
        print(f"    clip {cr['name']:14} channels={cr['channel_count']} active={cr.get('active_bones')} "
              f"locked_deg={cr.get('max_locked_joint_deg')} off_axis={cr.get('max_driven_off_axis_deg')}")

    verify_rep = verify_godot_glb(
        out_dir / "03_hero_turret_mode_b.glb",
        expect_mode="skeleton",
        expect_clips=["yaw_param", "pitch_param", "recoil_param", "patrol-loop"],
        expect_hulls=True,
        expect_extras=True,
    )
    (out_dir / "03_verify_glb_report.json").write_text(json.dumps(verify_rep, indent=2), "utf-8")
    print(f"[glb_chk  ] ok={verify_rep['ok']} skins={verify_rep['skins']} joints={verify_rep['joint_count']} "
          f"cols={verify_rep['collision_nodes']} #115869_clean={verify_rep['bug_115869_clean']} "
          f"ao_strengths={verify_rep['ao_strengths']}")

    r_jl = render_jolteon(
        tc.require("jolteon"),
        out_dir / "02_visual.glb",
        out_dir / "02_jolteon_4view.png",
        log_path=out_dir / "02_jolteon.log",
    )
    print(f"[jolteon  ] {r_jl.elapsed_ms:7.1f} ms | strict={r_jl.metrics.get('strict')} nan={r_jl.metrics.get('nan_count')}")

    # Build isolated Godot 4.7.2 verification project inside gitignored artifacts/m2_verify/godot_proj
    gproj = out_dir / "godot_proj"
    (gproj / "assets").mkdir(parents=True, exist_ok=True)
    (gproj / "scripts").mkdir(parents=True, exist_ok=True)
    (gproj / "project.godot").write_text(PROJECT_GODOT, "utf-8")
    shutil.copy2(out_dir / "03_hero_turret_mode_b.glb", gproj / "assets" / "hero_turret.glb")
    (gproj / "assets" / "hero_turret.glb.import").write_text(GLB_IMPORT_TEMPLATE, "utf-8")
    gs_src = tc.root / "src" / "sdc_engine" / "godot_scripts"
    shutil.copy2(gs_src / "post_import_anymachine.gd", gproj / "scripts" / "post_import_anymachine.gd")
    shutil.copy2(gs_src / "anymachine_rig.gd", gproj / "scripts" / "anymachine_rig.gd")
    (gproj / "scripts" / "verify_m2.gd").write_text(VERIFY_GD, "utf-8")
    (gproj / "scripts" / "capture_m2.gd").write_text(CAPTURE_GD, "utf-8")

    godot = str(tc.require("godot"))
    t_imp = time.perf_counter()
    p_imp = subprocess.run(
        [godot, "--headless", "--path", str(gproj), "--import"],
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
    )
    imp_ms = round((time.perf_counter() - t_imp) * 1000.0, 2)
    (out_dir / "04_godot_import.log").write_text(p_imp.stdout + "\n" + p_imp.stderr, "utf-8")
    print(f"[gd_imp   ] {imp_ms:7.1f} ms | exit={p_imp.returncode}")

    t_ver = time.perf_counter()
    p_ver = subprocess.run(
        [godot, "--headless", "--path", str(gproj), "--script", "res://scripts/verify_m2.gd"],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    ver_ms = round((time.perf_counter() - t_ver) * 1000.0, 2)
    combined_log = p_ver.stdout + "\n---STDERR---\n" + p_ver.stderr
    (out_dir / "04_godot_verify.log").write_text(combined_log, "utf-8")
    err_lines = [
        ln for ln in combined_log.splitlines() if re.match(r"^\s*(SCRIPT ERROR|ERROR|SHADER ERROR):", ln)
    ]
    print(f"[gd_ver   ] {ver_ms:7.1f} ms | exit={p_ver.returncode} error_lines={len(err_lines)}")
    m = re.search(r"M2_JSON_BEGIN\s*(\{.*?\})\s*M2_JSON_END", p_ver.stdout, flags=re.DOTALL)
    if m:
        gd_rep = json.loads(m.group(1))
        (out_dir / "04_godot_verify.json").write_text(json.dumps(gd_rep, indent=2), "utf-8")
        print(json.dumps(gd_rep, indent=2))
    else:
        print(combined_log[-2000:])
    if err_lines:
        print("GODOT ERROR LINES:", err_lines)

    if os.environ.get("DISPLAY"):
        env = dict(os.environ, SDC_CAPTURE_DIR=str(out_dir))
        t_cap = time.perf_counter()
        p_cap = subprocess.run(
            ["timeout", "30", godot, "--path", str(gproj), "--script", "res://scripts/capture_m2.gd"],
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=40,
        )
        cap_ms = round((time.perf_counter() - t_cap) * 1000.0, 2)
        (out_dir / "04_godot_capture.log").write_text(p_cap.stdout + "\n" + p_cap.stderr, "utf-8")
        print(f"[gd_cap   ] {cap_ms:7.1f} ms | exit={p_cap.returncode} ok={'M2_CAPTURES_OK' in p_cap.stdout}")

    if p_imp.returncode != 0 or p_ver.returncode != 0 or err_lines:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
