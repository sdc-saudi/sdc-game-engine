class_name TurretPlayer
extends Node3D
## Articulated hero defense turret driving `AnyMachineRig` Mode B `Skeleton3D`.
##
## Simultaneously blends 3 independent 0..1 linear parameters (`yaw`, `pitch`,
## `recoil`) via bone-filtered `AnimationNodeBlend2` nodes, including coupled
## twin coaxial hydraulic elevation pistons (`hyd_left`, `hyd_right`) in
## `pitch_param`'s `bones[]` list.

signal shot_fired(hit_crate: TargetCrate, hit_pos: Vector3, did_hit: bool)
signal params_changed(yaw: float, pitch: float, recoil: float)

const YAW_SPEED: float = 0.55
const PITCH_SPEED: float = 0.65
const FIRE_COOLDOWN_S: float = 0.28
const SHOT_RANGE_M: float = 40.0
const SHOT_IMPULSE_NS: float = 115.0
const MUZZLE_OFFSET_BARREL_LOCAL: Vector3 = Vector3(0.0, 0.0, -0.864)

const PIST_REST_AXIS_YUP: Vector3 = Vector3(0.0, 0.6, -0.8)
const PIST_CYL_LEN_M: float = 0.250
const PIST_ROD_LEN_M: float = 0.252
const PIST_BORE_BOTTOM_M: float = 0.028
const PIST_LEFT_BASE_LOCAL_TURRET: Vector3 = Vector3(-0.246, 0.070, -0.040)
const PIST_RIGHT_BASE_LOCAL_TURRET: Vector3 = Vector3(0.246, 0.070, -0.040)
const PIST_LEFT_TGT_LOCAL_ARM: Vector3 = Vector3(-0.246, -0.010, -0.280)
const PIST_RIGHT_TGT_LOCAL_ARM: Vector3 = Vector3(0.246, -0.010, -0.280)

var rig: AnyMachineRig
var yaw_val: float = 0.5
var pitch_val: float = 0.0
var recoil_val: float = 0.0
var patrol_active: bool = false
var manual_recoil_override: bool = false
var input_enabled: bool = true

var _cooldown_left: float = 0.0
var _recoil_timer: float = 0.0
var _tracer_timer: float = 0.0
var _muzzle_light: OmniLight3D
var _muzzle_flash: MeshInstance3D
var _tracer_mesh: MeshInstance3D
var _sight_dot: MeshInstance3D
var _barrel_bone_idx: int = -1
var _shader_mats: Array[ShaderMaterial] = []

@onready var _model_pivot: Node3D = $ModelPivot
@onready var _turret_glb: Node3D = $ModelPivot/HeroTurretModel


func _ready() -> void:
	rig = AnyMachineRig.new()
	rig.name = "AnyMachineRig"
	add_child(rig)
	var ok: bool = rig.bind(_turret_glb)
	if not ok:
		push_error("TurretPlayer: failed to bind AnyMachineRig to HeroTurretModel")
		return
	if rig.skeleton != null:
		_barrel_bone_idx = rig.skeleton.find_bone("barrel")

	_shader_mats = WeatheringHelper.apply_to_tree(
		_turret_glb,
		0.07,
		0.20,
		10.0,
		0.025,
		false,
	)
	_setup_fx_nodes()
	set_turret_params(0.5, 0.0, 0.0)


func _process(delta: float) -> void:
	if _cooldown_left > 0.0:
		_cooldown_left = maxf(0.0, _cooldown_left - delta)

	if _tracer_timer > 0.0:
		_tracer_timer = maxf(0.0, _tracer_timer - delta)
		var alpha: float = clampf(_tracer_timer / 0.22, 0.0, 1.0)
		_muzzle_light.light_energy = alpha * 7.5
		_muzzle_flash.visible = _tracer_timer > 0.08
		_tracer_mesh.visible = _tracer_timer > 0.0
	else:
		_muzzle_light.light_energy = 0.0
		_muzzle_flash.visible = false
		_tracer_mesh.visible = false

	var dirty: bool = false

	if input_enabled:
		var dyaw: float = Input.get_axis("yaw_right", "yaw_left")
		var dpitch: float = Input.get_axis("pitch_down", "pitch_up")

		if absf(dyaw) > 0.01 or absf(dpitch) > 0.01:
			if patrol_active:
				set_patrol(false)
			yaw_val = clampf(yaw_val + dyaw * YAW_SPEED * delta, 0.0, 1.0)
			pitch_val = clampf(pitch_val + dpitch * PITCH_SPEED * delta, 0.0, 1.0)
			dirty = true

		if Input.is_action_just_pressed("fire"):
			fire_shot()

	if not patrol_active and not manual_recoil_override and _recoil_timer > 0.0:
		_recoil_timer = maxf(0.0, _recoil_timer - delta)
		if _recoil_timer <= 0.0:
			recoil_val = 0.0
		else:
			var t_norm: float = clampf(1.0 - (_recoil_timer / 0.24), 0.0, 1.0)
			if t_norm < 0.18:
				recoil_val = clampf(t_norm / 0.18, 0.0, 1.0)
			else:
				var back: float = clampf((t_norm - 0.18) / 0.82, 0.0, 1.0)
				recoil_val = pow(maxf(0.0, 1.0 - back), 2.2)
		dirty = true
	elif not patrol_active and not manual_recoil_override and (
		not is_finite(recoil_val) or recoil_val > 0.0
	):
		recoil_val = 0.0
		dirty = true

	if dirty and not patrol_active:
		_apply_rig()

	_update_sight_dot()


func set_turret_params(yaw: float, pitch: float, recoil: float) -> void:
	if patrol_active:
		set_patrol(false)
	_recoil_timer = 0.0
	yaw_val = clampf(yaw, 0.0, 1.0)
	pitch_val = clampf(pitch, 0.0, 1.0)
	recoil_val = clampf(recoil, 0.0, 1.0)
	_apply_rig()


func set_single_param(pname: String, value: float, from_slider: bool = false) -> void:
	if patrol_active:
		set_patrol(false)
	var c: float = clampf(value, 0.0, 1.0)
	if pname == "yaw":
		yaw_val = c
	elif pname == "pitch":
		pitch_val = c
	elif pname == "recoil":
		recoil_val = c
		manual_recoil_override = from_slider and c > 0.001
		if manual_recoil_override:
			_recoil_timer = 0.0
	_apply_rig()


func set_patrol(enabled: bool) -> void:
	if rig == null:
		return
	patrol_active = enabled
	if enabled:
		rig.play_cycle("patrol-loop")
	else:
		rig.resume_params()
		_apply_rig()


func get_cooldown_ratio() -> float:
	if FIRE_COOLDOWN_S <= 0.0:
		return 0.0
	return clampf(_cooldown_left / FIRE_COOLDOWN_S, 0.0, 1.0)


func get_muzzle_world_transform() -> Transform3D:
	if rig == null or rig.skeleton == null or _barrel_bone_idx < 0:
		return _model_pivot.global_transform * Transform3D(Basis.IDENTITY, Vector3(0.0, 0.5, -1.12))
	var pose: Transform3D = rig.skeleton.get_bone_global_pose(_barrel_bone_idx)
	var bone_world: Transform3D = rig.skeleton.global_transform * pose
	var tip: Vector3 = bone_world * MUZZLE_OFFSET_BARREL_LOCAL
	return Transform3D(bone_world.basis.orthonormalized(), tip)


func fire_shot(force: bool = false, hold_recoil: float = -1.0) -> Dictionary:
	if not force and _cooldown_left > 0.0:
		return {"fired": false}
	if patrol_active:
		set_patrol(false)
	manual_recoil_override = false
	_cooldown_left = FIRE_COOLDOWN_S

	var mxf: Transform3D = get_muzzle_world_transform()
	var origin: Vector3 = mxf.origin
	var forward: Vector3 = (-mxf.basis.z).normalized()
	var end_pos: Vector3 = origin + forward * SHOT_RANGE_M

	var space: PhysicsDirectSpaceState3D = get_world_3d().direct_space_state
	var query: PhysicsRayQueryParameters3D = PhysicsRayQueryParameters3D.create(
		origin,
		end_pos,
		1 | 4,
	)
	var hit: Dictionary = space.intersect_ray(query)
	var hit_crate: TargetCrate = null
	var did_hit: bool = not hit.is_empty()
	var final_pos: Vector3 = end_pos
	if did_hit:
		final_pos = hit["position"] as Vector3
		var col: Object = hit["collider"] as Object
		if col is TargetCrate:
			hit_crate = col as TargetCrate
			var imp: Vector3 = (forward + Vector3(0.0, 0.24, 0.0)).normalized() * SHOT_IMPULSE_NS
			hit_crate.register_hit(imp, final_pos)

	_show_tracer(origin, final_pos)

	if hold_recoil >= 0.0:
		manual_recoil_override = true
		_recoil_timer = 0.0
		recoil_val = clampf(hold_recoil, 0.0, 1.0)
	else:
		_recoil_timer = 0.24
		recoil_val = 1.0
	_apply_rig()

	shot_fired.emit(hit_crate, final_pos, did_hit)
	return {
		"fired": true,
		"did_hit": did_hit,
		"hit_crate": hit_crate.crate_id if hit_crate != null else "",
		"origin": origin,
		"hit_pos": final_pos,
	}


func measure_piston_metrics() -> Dictionary:
	if rig == null or rig.skeleton == null:
		return {"ok": false}
	var sk: Skeleton3D = rig.skeleton
	var i_tur: int = sk.find_bone("turret")
	var i_arm: int = sk.find_bone("arm")
	var p_tur: Transform3D = sk.get_bone_global_pose(i_tur)
	var p_arm: Transform3D = sk.get_bone_global_pose(i_arm)

	var left: Dictionary = _measure_one_piston(
		sk,
		p_tur,
		p_arm,
		"pist_cyl_l",
		"pist_rod_l",
		PIST_LEFT_BASE_LOCAL_TURRET,
		PIST_LEFT_TGT_LOCAL_ARM,
	)
	var right: Dictionary = _measure_one_piston(
		sk,
		p_tur,
		p_arm,
		"pist_cyl_r",
		"pist_rod_r",
		PIST_RIGHT_BASE_LOCAL_TURRET,
		PIST_RIGHT_TGT_LOCAL_ARM,
	)
	return {
		"ok": true,
		"left": left,
		"right": right,
		"stroke_left_mm": float(left["stroke_mm"]),
		"stroke_right_mm": float(right["stroke_mm"]),
		"max_pin_detach_mm": maxf(float(left["pin_detach_mm"]), float(right["pin_detach_mm"])),
		"max_coaxial_err_mm": maxf(float(left["coaxial_err_mm"]), float(right["coaxial_err_mm"])),
		"max_axis_angle_deg": maxf(float(left["axis_angle_deg"]), float(right["axis_angle_deg"])),
		"min_engagement_mm": minf(float(left["engagement_mm"]), float(right["engagement_mm"])),
		"min_bottom_gap_mm": minf(float(left["bottom_gap_mm"]), float(right["bottom_gap_mm"])),
	}


func _measure_one_piston(
	sk: Skeleton3D,
	p_tur: Transform3D,
	p_arm: Transform3D,
	cyl_name: String,
	rod_name: String,
	base_local: Vector3,
	tgt_local: Vector3,
) -> Dictionary:
	var ic: int = sk.find_bone(cyl_name)
	var ir: int = sk.find_bone(rod_name)
	var pc: Transform3D = sk.get_bone_global_pose(ic)
	var pr: Transform3D = sk.get_bone_global_pose(ir)

	var exp_base: Vector3 = p_tur * base_local
	var exp_tgt: Vector3 = p_arm * tgt_local
	var chord: Vector3 = exp_tgt - exp_base
	var stroke: float = chord.length()
	var u_true: Vector3 = chord / maxf(stroke, 1e-6)

	var pin_b_err: float = pc.origin.distance_to(exp_base)
	var pin_t_err: float = pr.origin.distance_to(exp_tgt)
	var u_cyl: Vector3 = (pc.basis * PIST_REST_AXIS_YUP).normalized()
	var u_rod: Vector3 = (pr.basis * PIST_REST_AXIS_YUP).normalized()

	var ang_c: float = rad_to_deg(acos(clampf(u_cyl.dot(u_true), -1.0, 1.0)))
	var ang_r: float = rad_to_deg(acos(clampf(u_rod.dot(u_true), -1.0, 1.0)))

	# Perpendicular radial deviation of the rod's inner tip relative to the cylinder bore axis.
	var rod_tail: Vector3 = pr.origin - u_rod * PIST_ROD_LEN_M
	var rel: Vector3 = rod_tail - pc.origin
	var perp: Vector3 = rel - u_cyl * rel.dot(u_cyl)
	var cyl_mouth: Vector3 = pc.origin + u_cyl * PIST_CYL_LEN_M
	var rel_m: Vector3 = cyl_mouth - pr.origin
	var perp_m: Vector3 = rel_m - u_rod * rel_m.dot(u_rod)

	var engagement: float = PIST_CYL_LEN_M + PIST_ROD_LEN_M - stroke
	var bottom_gap: float = stroke - PIST_ROD_LEN_M - PIST_BORE_BOTTOM_M
	return {
		"stroke_mm": stroke * 1000.0,
		"pin_detach_mm": maxf(pin_b_err, pin_t_err) * 1000.0,
		"coaxial_err_mm": maxf(perp.length(), perp_m.length()) * 1000.0,
		"axis_angle_deg": maxf(ang_c, ang_r),
		"engagement_mm": engagement * 1000.0,
		"bottom_gap_mm": bottom_gap * 1000.0,
	}


func _apply_rig() -> void:
	if rig == null:
		return
	rig.set_params({
		"yaw": yaw_val,
		"pitch": pitch_val,
		"recoil": recoil_val,
	})
	params_changed.emit(yaw_val, pitch_val, recoil_val)


func _setup_fx_nodes() -> void:
	_muzzle_light = OmniLight3D.new()
	_muzzle_light.name = "MuzzleFlashLight"
	_muzzle_light.light_color = Color(1.0, 0.76, 0.34)
	_muzzle_light.light_energy = 0.0
	_muzzle_light.omni_range = 6.5
	_muzzle_light.shadow_enabled = false
	add_child(_muzzle_light)

	_muzzle_flash = MeshInstance3D.new()
	_muzzle_flash.name = "MuzzleFlashCore"
	_muzzle_flash.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	var f_sph := SphereMesh.new()
	f_sph.radius = 0.11
	f_sph.height = 0.22
	_muzzle_flash.mesh = f_sph
	var fmat := StandardMaterial3D.new()
	fmat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	fmat.albedo_color = Color(1.0, 0.88, 0.45)
	_muzzle_flash.material_override = fmat
	_muzzle_flash.visible = false
	add_child(_muzzle_flash)

	_tracer_mesh = MeshInstance3D.new()
	_tracer_mesh.name = "ShotTracer"
	_tracer_mesh.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	var cyl := CylinderMesh.new()
	cyl.top_radius = 0.024
	cyl.bottom_radius = 0.036
	cyl.height = 1.0
	cyl.radial_segments = 10
	_tracer_mesh.mesh = cyl
	var tmat := StandardMaterial3D.new()
	tmat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	tmat.albedo_color = Color(1.0, 0.80, 0.28)
	_tracer_mesh.material_override = tmat
	_tracer_mesh.visible = false
	add_child(_tracer_mesh)

	_sight_dot = MeshInstance3D.new()
	_sight_dot.name = "AimDot"
	_sight_dot.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	var sph := SphereMesh.new()
	sph.radius = 0.045
	sph.height = 0.090
	_sight_dot.mesh = sph
	var smat := StandardMaterial3D.new()
	smat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	smat.albedo_color = Color(0.28, 0.96, 0.88)
	_sight_dot.material_override = smat
	add_child(_sight_dot)


func _show_tracer(origin: Vector3, end_pos: Vector3) -> void:
	var seg: Vector3 = end_pos - origin
	var dist: float = seg.length()
	if dist < 0.05:
		return
	_muzzle_light.global_position = origin
	_muzzle_light.light_energy = 7.5
	_muzzle_flash.global_position = origin
	_muzzle_flash.visible = true
	var mid: Vector3 = origin + seg * 0.5
	var up_axis: Vector3 = seg / dist
	var ref: Vector3 = Vector3.RIGHT if absf(up_axis.y) > 0.9 else Vector3.UP
	var x_axis: Vector3 = ref.cross(up_axis).normalized()
	var z_axis: Vector3 = x_axis.cross(up_axis).normalized()
	var b := Basis(x_axis, up_axis * dist, z_axis)
	_tracer_mesh.global_transform = Transform3D(b, mid)
	_tracer_mesh.visible = true
	_tracer_timer = 0.22


func _update_sight_dot() -> void:
	if _sight_dot == null or not is_inside_tree():
		return
	var world_3d: World3D = get_world_3d()
	if world_3d == null:
		return
	var mxf: Transform3D = get_muzzle_world_transform()
	var origin: Vector3 = mxf.origin
	var forward: Vector3 = (-mxf.basis.z).normalized()
	var q: PhysicsRayQueryParameters3D = PhysicsRayQueryParameters3D.create(
		origin,
		origin + forward * SHOT_RANGE_M,
		1 | 4,
	)
	var hit: Dictionary = world_3d.direct_space_state.intersect_ray(q)
	if hit.is_empty():
		_sight_dot.visible = false
	else:
		_sight_dot.visible = true
		var pos: Vector3 = hit["position"] as Vector3
		var nrm: Vector3 = hit["normal"] as Vector3
		_sight_dot.global_position = pos + nrm * 0.03
