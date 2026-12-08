extends SceneTree
## Headless verification harness for SDC Sculta->Hullyeah->BoneDry->Godot 4.7.2 pipeline.


func _initialize() -> void:
	_run_verify.call_deferred()


func _run_verify() -> void:
	await process_frame
	var errors: Array[String] = []
	var engine_ver: String = Engine.get_version_info().get("string", "unknown")
	var physics_3d: String = str(ProjectSettings.get_setting("physics/3d/physics_engine", "unknown"))

	# 1. Compile-all scripts check (autoload-safe)
	var scripts_checked: int = 0
	var dir: DirAccess = DirAccess.open("res://scripts")
	if dir != null:
		dir.list_dir_begin()
		var fname: String = dir.get_next()
		while fname != "":
			if fname.ends_with(".gd"):
				var res: Resource = load("res://scripts/" + fname)
				if res == null:
					errors.append("Failed to load script: " + fname)
				else:
					scripts_checked += 1
			fname = dir.get_next()

	# 2. Load imported GLB scene
	var packed: PackedScene = load("res://assets/turret_hinge.glb") as PackedScene
	if packed == null:
		errors.append("Failed to load res://assets/turret_hinge.glb")
		_finish(errors, {})
		return

	var instance: Node3D = packed.instantiate() as Node3D
	root.add_child(instance)

	# 3. Traverse scene tree for MeshInstance3D, StaticBody3D, CollisionShape3D, extras
	var mesh_names: Array[String] = []
	var static_bodies: int = 0
	var convex_shapes: int = 0
	var col_parents: Dictionary = {}
	var extras_nodes: Array[String] = []
	var stack: Array[Node] = [instance]
	while not stack.is_empty():
		var cur: Node = stack.pop_back()
		if cur is MeshInstance3D:
			mesh_names.append(cur.name)
		elif cur is StaticBody3D:
			static_bodies += 1
			var pname: String = cur.get_parent().name if cur.get_parent() != null else "<root>"
			col_parents[pname] = int(col_parents.get(pname, 0)) + 1
		elif cur is CollisionShape3D:
			var cs: CollisionShape3D = cur as CollisionShape3D
			if cs.shape is ConvexPolygonShape3D:
				convex_shapes += 1
		if cur.has_meta("extras"):
			extras_nodes.append(cur.name)
		for ch: Node in cur.get_children():
			stack.append(ch)

	# 4. Verify AnyMachineController binding, extras manifest, clips, -loop mode, clamping & kinematics
	var ctrl := AnyMachineController.new()
	root.add_child(ctrl)
	var bound: bool = ctrl.bind(instance)
	if not bound:
		errors.append("AnyMachineController failed to bind AnimationPlayer")

	var anim_info: Dictionary = {}
	if ctrl.anim_player != null:
		for aname: StringName in ctrl.anim_player.get_animation_list():
			var anim: Animation = ctrl.anim_player.get_animation(aname)
			anim_info[String(aname)] = {
				"length": snappedf(anim.length, 0.0001),
				"loop_mode": anim.loop_mode,
				"tracks": anim.get_track_count(),
			}

	var arm_node: Node3D = instance.find_child("arm", true, false) as Node3D
	var turret_node: Node3D = instance.find_child("turret", true, false) as Node3D
	if arm_node == null or turret_node == null:
		errors.append("Missing expected articulated nodes (turret/arm)")

	# Tip probe point in rest-pose Y-up meters:
	# Sculta Z-up (0.219, 0, 0.132) -> glTF Y-up (0.219, 0.132, 0)
	var tip_local := Vector3(0.219, 0.132, 0.0)
	var poses: Dictionary = {}
	if bound and arm_node != null and turret_node != null:
		ctrl.seek_param("yaw", -0.3)
		var yaw_clamp_lo: Vector3 = arm_node.global_transform * tip_local
		ctrl.seek_param("yaw", 0.0)
		var yaw_0: Vector3 = arm_node.global_transform * tip_local
		ctrl.seek_param("yaw", 0.5)
		var yaw_half: Vector3 = arm_node.global_transform * tip_local
		ctrl.seek_param("yaw", 1.0)
		var yaw_1: Vector3 = arm_node.global_transform * tip_local
		ctrl.seek_param("yaw", 1.4)
		var yaw_clamp_hi: Vector3 = arm_node.global_transform * tip_local

		ctrl.seek_param("pitch", 0.0)
		var pitch_0: Vector3 = arm_node.global_transform * tip_local
		ctrl.seek_param("pitch", 1.0)
		var pitch_1: Vector3 = arm_node.global_transform * tip_local

		var clamp_lo_err: float = yaw_clamp_lo.distance_to(yaw_0)
		var clamp_hi_err: float = yaw_clamp_hi.distance_to(yaw_1)
		if clamp_lo_err > 0.00001 or clamp_hi_err > 0.00001:
			errors.append("Clamping error exceeded 1e-5 m")
		if yaw_0.distance_to(yaw_1) < 0.25:
			errors.append("Yaw sweep did not move arm tip as expected")
		if (pitch_1.y - pitch_0.y) < 0.18:
			errors.append("Pitch sweep did not lift arm tip as expected")

		poses = {
			"yaw_0_tip": _v3(yaw_0),
			"yaw_0.5_tip": _v3(yaw_half),
			"yaw_1_tip": _v3(yaw_1),
			"yaw_clamp_err_m": maxf(clamp_lo_err, clamp_hi_err),
			"pitch_0_tip": _v3(pitch_0),
			"pitch_1_tip": _v3(pitch_1),
			"pitch_lift_dy_m": snappedf(pitch_1.y - pitch_0.y, 0.0001),
		}

	if static_bodies == 0 or convex_shapes == 0:
		errors.append("No StaticBody3D / ConvexPolygonShape3D generated from -convcolonly nodes")
	if ctrl.manifest.is_empty():
		errors.append("glTF extras.anymachine manifest did not survive Godot import")

	# Check patrol loop mode (Animation.LOOP_LINEAR == 1)
	var patrol_loop_ok: bool = false
	for k: String in anim_info.keys():
		if k.begins_with("patrol") and int(anim_info[k]["loop_mode"]) == Animation.LOOP_LINEAR:
			patrol_loop_ok = true
	if not patrol_loop_ok:
		errors.append("Expected patrol animation to import with LOOP_LINEAR")

	var report: Dictionary = {
		"godot_version": engine_ver,
		"physics_3d": physics_3d,
		"scripts_checked": scripts_checked,
		"mesh_instances": mesh_names,
		"static_bodies": static_bodies,
		"convex_shapes": convex_shapes,
		"colliders_by_parent": col_parents,
		"extras_nodes": extras_nodes,
		"manifest_schema": ctrl.manifest.get("schema", ""),
		"manifest_params": ctrl.manifest.get("params", {}).keys(),
		"animations": anim_info,
		"patrol_loop_linear": patrol_loop_ok,
		"poses": poses,
		"ok": errors.is_empty(),
		"errors": errors,
	}
	_finish(errors, report)


func _v3(v: Vector3) -> Array[float]:
	return [snappedf(v.x, 0.0001), snappedf(v.y, 0.0001), snappedf(v.z, 0.0001)]


func _finish(errors: Array[String], report: Dictionary) -> void:
	print(JSON.stringify(report, "  "))
	quit(0 if errors.is_empty() else 1)
