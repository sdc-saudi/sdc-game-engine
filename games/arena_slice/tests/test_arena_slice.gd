extends SceneTree
## Automated headless verification suite for `games/arena_slice/`.
## Never calls bare `assert()` (which halts without exit in headless runs).

var _errors: Array[String] = []


func _initialize() -> void:
	_run.call_deferred()


func _check(cond: bool, msg: String) -> void:
	if not cond:
		_errors.append(msg)
		push_error("ARENA_TEST_FAIL: " + msg)


func _run() -> void:
	var packed: PackedScene = load("res://scenes/main_arena.tscn") as PackedScene
	_check(packed != null, "Failed loading res://scenes/main_arena.tscn")
	if packed == null:
		_finish({})
		return

	var arena: ArenaGame = packed.instantiate() as ArenaGame
	_check(arena != null, "MainArena root must be ArenaGame")
	root.add_child(arena)
	arena.turret.input_enabled = false

	await process_frame
	await physics_frame
	await physics_frame

	var rig: AnyMachineRig = arena.turret.rig
	_check(rig != null and rig.skeleton != null, "AnyMachineRig / Skeleton3D missing")
	var sk: Skeleton3D = rig.skeleton

	# 1. Skeleton bone count & coupled multi-bone `bones[]` contract
	var expected_bones: Array[String] = [
		"base",
		"turret",
		"arm",
		"barrel",
		"pist_cyl_l",
		"pist_cyl_r",
		"pist_rod_l",
		"pist_rod_r",
	]
	_check(sk.get_bone_count() == 8, "Expected 8 bones, got %d" % sk.get_bone_count())
	for bname: String in expected_bones:
		_check(sk.find_bone(bname) >= 0, "Missing bone: " + bname)

	var params: Dictionary = rig.manifest.get("params", {})
	var pitch_spec: Dictionary = params.get("pitch", {})
	var pitch_bones: Array = pitch_spec.get("bones", []) as Array
	for pb: String in ["arm", "pist_cyl_l", "pist_rod_l", "pist_cyl_r", "pist_rod_r"]:
		_check(pitch_bones.has(pb), "pitch.bones missing coupled bone: " + pb)

	# 2. Verify post-import AnimatableBody3D upgrade & zero nested StaticBody3D on crates
	var anim_bodies: int = 0
	var root_static: int = 0
	var stack: Array[Node] = [arena.turret]
	while not stack.is_empty():
		var cur: Node = stack.pop_back()
		if cur is AnimatableBody3D:
			anim_bodies += 1
			var ab: AnimatableBody3D = cur as AnimatableBody3D
			_check(not ab.sync_to_physics, "AnimatableBody3D should have sync_to_physics=false")
		elif cur is StaticBody3D:
			root_static += 1
		for ch: Node in cur.get_children():
			stack.append(ch)
	_check(anim_bodies >= 8, "Expected >= 8 AnimatableBody3D on moving links, got %d" % anim_bodies)
	_check(root_static == 2, "Expected 2 StaticBody3D on fixed base, got %d" % root_static)

	var crate_nested_static: int = 0
	for tc: TargetCrate in arena.get_crates():
		var cs: Array[Node] = [tc]
		while not cs.is_empty():
			var n: Node = cs.pop_back()
			if n is StaticBody3D:
				crate_nested_static += 1
			for c: Node in n.get_children():
				cs.append(c)
	_check(
		crate_nested_static == 0,
		"TargetCrate still has %d nested StaticBody3D nodes" % crate_nested_static,
	)

	# 3. Verify sdc_weathering.gdshader is bound across turret, kit, and targets
	var shader_surfaces: int = _count_weathering_surfaces(arena)
	_check(shader_surfaces >= 20, "Expected >= 20 weathered surfaces, got %d" % shader_surfaces)

	# 4. Out-of-range & non-finite (NaN/Inf) clamping check
	_check(is_equal_approx(rig.set_param("yaw", -0.3), 0.0), "yaw clamp low failed")
	_check(is_equal_approx(rig.set_param("pitch", 1.4), 1.0), "pitch clamp high failed")
	_check(is_equal_approx(rig.set_param("recoil", 2.2), 1.0), "recoil clamp high failed")
	_check(is_equal_approx(rig.set_param("recoil", NAN), 0.0), "recoil NaN guard failed")
	_check(is_equal_approx(rig.set_param("yaw", INF), 0.0), "yaw Inf guard failed")
	_check(is_finite(rig.get_param("recoil")), "recoil stored non-finite value")

	# 5. Exhaustive 90-pose simultaneous 3-axis sweep (incl. mid-frame non-keyframe values!)
	var yaw_samples: Array[float] = [0.0, 0.23, 0.50, 0.77, 1.0]
	var pitch_samples: Array[float] = [0.0, 0.17, 0.37, 0.50, 0.73, 1.0]
	var recoil_samples: Array[float] = [0.0, 0.45, 1.0]

	var max_fk_err_mm: float = 0.0
	var max_pin_detach_mm: float = 0.0
	var max_coax_err_mm: float = 0.0
	var max_axis_ang_deg: float = 0.0
	var min_engagement_mm: float = 9999.0
	var min_bottom_gap_mm: float = 9999.0
	var min_stroke_mm: float = 9999.0
	var max_stroke_mm: float = 0.0
	var barrel_idx: int = sk.find_bone("barrel")

	for yv: float in yaw_samples:
		for pv: float in pitch_samples:
			for rv: float in recoil_samples:
				arena.turret.set_turret_params(yv, pv, rv)
				var bpose: Transform3D = sk.get_bone_global_pose(barrel_idx)
				var fk_exp: Vector3 = _expected_barrel_origin_yup(yv, pv, rv)
				var fk_err: float = bpose.origin.distance_to(fk_exp) * 1000.0
				max_fk_err_mm = maxf(max_fk_err_mm, fk_err)

				var pm: Dictionary = arena.turret.measure_piston_metrics()
				max_pin_detach_mm = maxf(max_pin_detach_mm, float(pm["max_pin_detach_mm"]))
				max_coax_err_mm = maxf(max_coax_err_mm, float(pm["max_coaxial_err_mm"]))
				max_axis_ang_deg = maxf(max_axis_ang_deg, float(pm["max_axis_angle_deg"]))
				min_engagement_mm = minf(min_engagement_mm, float(pm["min_engagement_mm"]))
				min_bottom_gap_mm = minf(min_bottom_gap_mm, float(pm["min_bottom_gap_mm"]))
				min_stroke_mm = minf(min_stroke_mm, float(pm["stroke_left_mm"]))
				max_stroke_mm = maxf(max_stroke_mm, float(pm["stroke_left_mm"]))

	_check(max_fk_err_mm <= 1.0, "Simultaneous 3-DoF FK err %.3f mm > 1.0 mm" % max_fk_err_mm)
	_check(max_pin_detach_mm <= 0.10, "Piston pin detach %.4f mm > 0.10 mm" % max_pin_detach_mm)
	_check(max_coax_err_mm <= 0.25, "Piston coaxial err %.4f mm > 0.25 mm" % max_coax_err_mm)
	_check(min_engagement_mm >= 55.0, "Piston engagement %.2f mm < 55.0 mm" % min_engagement_mm)
	_check(min_bottom_gap_mm >= 18.0, "Piston bottom gap %.2f mm < 18.0 mm" % min_bottom_gap_mm)
	_check(absf(min_stroke_mm - 300.0) < 0.5, "Rest stroke %.2f mm != 300.0 mm" % min_stroke_mm)
	_check(absf(max_stroke_mm - 441.1) < 0.8, "Max stroke %.2f mm != 441.1 mm" % max_stroke_mm)

	# 6. Verify BoneAttachment3D tracking offset on barrel and pist_cyl_r
	arena.turret.set_turret_params(0.77, 0.73, 0.80)
	await process_frame
	await physics_frame
	var max_ba_err_mm: float = 0.0
	for ch: Node in sk.get_children():
		if ch is BoneAttachment3D:
			var ba: BoneAttachment3D = ch as BoneAttachment3D
			var bi: int = sk.find_bone(ba.bone_name)
			if bi >= 0:
				var gp: Transform3D = sk.get_bone_global_pose(bi)
				var err: float = ba.transform.origin.distance_to(gp.origin) * 1000.0
				max_ba_err_mm = maxf(max_ba_err_mm, err)
	_check(max_ba_err_mm <= 0.10, "BoneAttachment3D offset %.4f mm > 0.10 mm" % max_ba_err_mm)

	# 7. Patrol cycle switch & resume
	arena.turret.set_patrol(true)
	_check(arena.turret.patrol_active, "Patrol should be active")
	await process_frame
	arena.turret.set_patrol(false)
	_check(not arena.turret.patrol_active, "Patrol should resume params")

	# 8. Live Jolt raycast firing + RigidBody3D knockback + score signal + reset
	arena.reset_arena()
	await physics_frame
	await physics_frame
	var front_crate: TargetCrate = arena.get_node("Targets/Crate_CenterFront") as TargetCrate
	var start_pos: Vector3 = front_crate.global_position
	var sig_scores: Array[int] = []
	arena.score_changed.connect(
		func(ns: int, _h: int, _s: int) -> void: sig_scores.append(ns)
	)

	var shot_res: Dictionary = arena.turret.fire_shot(true)
	_check(bool(shot_res.get("fired", false)), "Turret shot failed to fire")
	_check(
		str(shot_res.get("hit_crate", "")) == "center_front",
		"Expected raycast hit on center_front, got: " + str(shot_res),
	)
	_check(arena.score == 150, "Expected score 150 (100+50 bonus), got %d" % arena.score)
	_check(arena.hits == 1 and arena.shots == 1, "Expected 1/1 hits/shots")
	_check(sig_scores.has(150), "score_changed signal did not emit 150")

	for _step: int in range(28):
		await physics_frame
	var disp_m: float = front_crate.global_position.distance_to(start_pos)
	_check(disp_m >= 0.45, "Jolt crate displacement %.3f m < 0.45 m" % disp_m)

	# 8b. Regression check: recoil decay hitting exact _recoil_timer==0.0 must never produce NaN
	arena.turret._process(0.06)
	arena.turret._process(0.18)
	arena.turret._process(0.10)
	_check(is_finite(arena.turret.recoil_val), "recoil_val became non-finite after full decay")
	_check(
		is_equal_approx(arena.turret.recoil_val, 0.0),
		"recoil_val did not settle to 0.0 (got %s)" % str(arena.turret.recoil_val),
	)
	_check(is_finite(rig.get_param("recoil")), "rig recoil param non-finite after decay")
	var rec_lbl: Label = arena.hud.get_node(
		"MarginRoot/BottomRow/ControlPanel/VBox/RecoilRow/Value"
	) as Label
	_check(
		rec_lbl != null and not rec_lbl.text.to_lower().contains("nan"),
		"HUD recoil readout contains NaN: " + (rec_lbl.text if rec_lbl != null else "<null>"),
	)
	# Also test exact single-step overshoot (delta == 0.24)
	arena.turret.fire_shot(true)
	arena.turret._process(0.24)
	_check(
		is_finite(arena.turret.recoil_val) and is_equal_approx(arena.turret.recoil_val, 0.0),
		"recoil_val failed single-step exact 0.24s decay: %s" % str(arena.turret.recoil_val),
	)

	arena.reset_arena()
	await physics_frame
	var reset_err_m: float = front_crate.global_position.distance_to(start_pos)
	_check(arena.score == 0 and arena.hits == 0 and arena.shots == 0, "Reset did not clear stats")
	_check(reset_err_m <= 0.03, "Reset crate drift %.4f m > 0.03 m" % reset_err_m)

	_finish({
		"ok": _errors.is_empty(),
		"poses_tested": yaw_samples.size() * pitch_samples.size() * recoil_samples.size(),
		"bones": sk.get_bone_count(),
		"pitch_bones": pitch_bones,
		"animatable_bodies": anim_bodies,
		"root_static_bodies": root_static,
		"weathered_surfaces": shader_surfaces,
		"max_fk_err_mm": snappedf(max_fk_err_mm, 0.0001),
		"max_pin_detach_mm": snappedf(max_pin_detach_mm, 0.0001),
		"max_coaxial_err_mm": snappedf(max_coax_err_mm, 0.0001),
		"max_axis_angle_deg": snappedf(max_axis_ang_deg, 0.0001),
		"stroke_range_mm": [snappedf(min_stroke_mm, 0.01), snappedf(max_stroke_mm, 0.01)],
		"min_engagement_mm": snappedf(min_engagement_mm, 0.01),
		"min_bottom_gap_mm": snappedf(min_bottom_gap_mm, 0.01),
		"max_bone_attachment_err_mm": snappedf(max_ba_err_mm, 0.0001),
		"crate_knockback_m": snappedf(disp_m, 0.001),
		"errors": _errors,
	})


func _expected_barrel_origin_yup(yv: float, pv: float, rv: float) -> Vector3:
	var yaw_rad: float = deg_to_rad(yv * 120.0)
	var pitch_rad: float = deg_to_rad(pv * 60.0)
	var recoil_m: float = rv * 0.14
	var q_yaw := Quaternion(Vector3.UP, yaw_rad)
	var q_pitch := Quaternion(Vector3.RIGHT, pitch_rad)
	var t_tur := Vector3(0.0, 0.240, 0.0)
	var t_arm_local := Vector3(0.0, 0.260, 0.0)
	var t_bar_local := Vector3(0.0, 0.0, -0.260 + recoil_m)
	return t_tur + q_yaw * (t_arm_local + q_pitch * t_bar_local)


func _count_weathering_surfaces(node: Node) -> int:
	var total: int = 0
	if node is MeshInstance3D:
		var mi: MeshInstance3D = node as MeshInstance3D
		if mi.mesh != null:
			for s: int in range(mi.mesh.get_surface_count()):
				var mat: Material = mi.get_active_material(s)
				if mat is ShaderMaterial:
					var sh: Shader = (mat as ShaderMaterial).shader
					if sh != null and sh.resource_path.ends_with("sdc_weathering.gdshader"):
						total += 1
	for ch: Node in node.get_children():
		total += _count_weathering_surfaces(ch)
	return total


func _finish(report: Dictionary) -> void:
	print("SDC_ARENA_TEST_JSON:" + JSON.stringify(report))
	quit(0 if _errors.is_empty() else 1)
