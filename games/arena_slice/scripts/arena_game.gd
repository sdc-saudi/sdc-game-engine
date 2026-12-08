class_name ArenaGame
extends Node3D
## Main controller for the SDC Arena Slice vertical slice.
##
## Coordinates the static hard-surface kit (`sdc_weathering.gdshader`), emissive
## floodlight optic boosts, articulated `TurretPlayer`, Jolt `RigidBody3D`
## `TargetCrate` scoring/reset loop, 3 cameras, and `ArenaHUD`.

signal score_changed(new_score: int, hits: int, shots: int)

const CAMERA_NAMES: Array[String] = [
	"OVER-SHOULDER",
	"ARENA OVERVIEW",
	"PISTON CLOSE-UP",
]

var score: int = 0
var hits: int = 0
var shots: int = 0
var active_cam_index: int = 0
var _cleared_ids: Dictionary = {}
var _crates: Array[TargetCrate] = []
var _cameras: Array[Camera3D] = []

@onready var turret: TurretPlayer = $HeroTurret
@onready var hud: ArenaHUD = $HUD
@onready var _kit_root: Node3D = $ArenaKit
@onready var _targets_root: Node3D = $Targets
@onready var _cam_shoulder: Camera3D = $Cameras/ShoulderCam
@onready var _cam_overview: Camera3D = $Cameras/OverviewCam
@onready var _cam_piston: Camera3D = $Cameras/PistonCloseCam


func _ready() -> void:
	_cameras = [_cam_shoulder, _cam_overview, _cam_piston]
	select_camera(0)

	# Apply dual-renderer weathering shader over Hullyeah baked static kit maps.
	WeatheringHelper.apply_to_tree(_kit_root, 0.14, 0.28, 3.8, 0.055, false)
	_boost_floodlight_optics(_kit_root)
	_tune_renderer_exposure()

	for ch: Node in _targets_root.get_children():
		if ch is TargetCrate:
			var tc: TargetCrate = ch as TargetCrate
			_crates.append(tc)
			tc.hit_recorded.connect(_on_crate_hit)

	turret.shot_fired.connect(_on_shot_fired)
	turret.params_changed.connect(_on_params_changed)

	hud.slider_param_changed.connect(_on_hud_slider)
	hud.fire_requested.connect(func() -> void: turret.fire_shot())
	hud.camera_cycle_requested.connect(cycle_camera)
	hud.reset_requested.connect(reset_arena)
	hud.patrol_toggled.connect(_on_patrol_toggled)

	_refresh_hud_stats()
	hud.update_params(turret.yaw_val, turret.pitch_val, turret.recoil_val)


func _process(_delta: float) -> void:
	if Input.is_action_just_pressed("toggle_camera"):
		cycle_camera()
	if Input.is_action_just_pressed("reset_arena"):
		reset_arena()
	if Input.is_action_just_pressed("patrol_toggle"):
		_on_patrol_toggled()

	var pm: Dictionary = turret.measure_piston_metrics()
	var stroke_mm: float = float(pm.get("stroke_left_mm", 300.0))
	var coax_mm: float = float(pm.get("max_coaxial_err_mm", 0.0))
	hud.update_telemetry(
		CAMERA_NAMES[active_cam_index],
		stroke_mm,
		coax_mm,
		turret.get_cooldown_ratio(),
	)


func select_camera(index: int) -> void:
	if _cameras.is_empty():
		return
	active_cam_index = posmod(index, _cameras.size())
	for i: int in range(_cameras.size()):
		_cameras[i].current = (i == active_cam_index)


func cycle_camera() -> void:
	select_camera(active_cam_index + 1)


func get_crates() -> Array[TargetCrate]:
	return _crates


func reset_arena() -> void:
	score = 0
	hits = 0
	shots = 0
	_cleared_ids.clear()
	for tc: TargetCrate in _crates:
		tc.reset_crate()
	turret.manual_recoil_override = false
	turret.set_turret_params(0.5, 0.0, 0.0)
	hud.set_patrol_label(false)
	_refresh_hud_stats()
	score_changed.emit(score, hits, shots)


func _on_shot_fired(hit_crate: TargetCrate, _hit_pos: Vector3, _did_hit: bool) -> void:
	shots += 1
	if hit_crate != null:
		hits += 1
	_refresh_hud_stats()
	score_changed.emit(score, hits, shots)


func _on_crate_hit(crate: TargetCrate, points: int, _first_hit: bool) -> void:
	score += points
	_cleared_ids[crate.crate_id] = true
	_refresh_hud_stats()
	score_changed.emit(score, hits, shots)


func _on_params_changed(yaw: float, pitch: float, recoil: float) -> void:
	hud.update_params(yaw, pitch, recoil)
	hud.set_patrol_label(turret.patrol_active)


func _on_hud_slider(param_name: String, value: float) -> void:
	turret.set_single_param(param_name, value, true)


func _on_patrol_toggled() -> void:
	turret.set_patrol(not turret.patrol_active)
	hud.set_patrol_label(turret.patrol_active)


func _refresh_hud_stats() -> void:
	hud.update_stats(score, hits, shots, _cleared_ids.size(), _crates.size())


func _tune_renderer_exposure() -> void:
	# Normalize LDR radiance scaling so GL Compatibility (WebGL2) matches Forward Plus exposure.
	if RenderingServer.get_current_rendering_method() != "gl_compatibility":
		return
	var we: WorldEnvironment = get_node_or_null("Environment/WorldEnvironment") as WorldEnvironment
	if we != null and we.environment != null:
		we.environment.tonemap_exposure = 0.68
		we.environment.ambient_light_energy = 0.42
	var sun: DirectionalLight3D = get_node_or_null("Environment/KeySun") as DirectionalLight3D
	if sun != null:
		sun.light_energy = 1.05
	var rim: DirectionalLight3D = get_node_or_null("Environment/SkyRim") as DirectionalLight3D
	if rim != null:
		rim.light_energy = 0.30
	var fill: OmniLight3D = get_node_or_null("Environment/TurretFillLight") as OmniLight3D
	if fill != null:
		fill.light_energy = 0.40
	var back: OmniLight3D = get_node_or_null("Environment/RangeBackLight") as OmniLight3D
	if back != null:
		back.light_energy = 0.65


func _boost_floodlight_optics(root: Node) -> void:
	var glow_mat := StandardMaterial3D.new()
	glow_mat.albedo_color = Color(1.0, 0.96, 0.88)
	glow_mat.roughness = 0.15
	glow_mat.emission_enabled = true
	glow_mat.emission = Color(1.0, 0.93, 0.78)
	glow_mat.emission_energy_multiplier = 2.6

	var stack: Array[Node] = [root]
	while not stack.is_empty():
		var cur: Node = stack.pop_back()
		if cur is MeshInstance3D and cur.name == "lamp_optic":
			(cur as MeshInstance3D).material_override = glow_mat
		for ch: Node in cur.get_children():
			stack.append(ch)
