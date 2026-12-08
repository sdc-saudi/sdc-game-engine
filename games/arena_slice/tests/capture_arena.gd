extends SceneTree
## Multi-angle visual proof capture for `games/arena_slice/` (Forward+ & GL Compatibility).
## Run on DISPLAY=:0 with:
##   timeout 45 godot --path games/arena_slice --script res://tests/capture_arena.gd \
##       -- --out-dir /abs/path [--tag fp|gl] [--subset quick]

var _out_dir: String = ""
var _tag: String = "fp"
var _quick: bool = false


func _initialize() -> void:
	var args: PackedStringArray = OS.get_cmdline_user_args()
	var i: int = 0
	while i < args.size():
		if args[i] == "--out-dir" and i + 1 < args.size():
			_out_dir = args[i + 1]
			i += 2
		elif args[i] == "--tag" and i + 1 < args.size():
			_tag = args[i + 1]
			i += 2
		elif args[i] == "--subset" and i + 1 < args.size():
			_quick = (args[i + 1] == "quick")
			i += 2
		else:
			i += 1
	if _out_dir == "":
		_out_dir = ProjectSettings.globalize_path("res://exports/captures")
	DirAccess.make_dir_recursive_absolute(_out_dir)
	_run.call_deferred()


func _snap(filename: String) -> void:
	await process_frame
	await process_frame
	await RenderingServer.frame_post_draw
	var img: Image = root.get_viewport().get_texture().get_image()
	if img == null or img.is_empty():
		push_error("Capture failed (empty image): " + filename)
		return
	var dst: String = _out_dir.path_join(filename)
	var err: Error = img.save_png(dst)
	if err != OK:
		push_error("Failed saving %s (err=%d)" % [dst, err])
	else:
		print("SAVED:" + dst)


func _run() -> void:
	var packed: PackedScene = load("res://scenes/main_arena.tscn") as PackedScene
	if packed == null:
		push_error("Cannot load main_arena.tscn")
		quit(1)
		return

	var arena: ArenaGame = packed.instantiate() as ArenaGame
	root.add_child(arena)
	arena.turret.input_enabled = false

	var hero_cam := Camera3D.new()
	hero_cam.name = "HeroThreeQuarterCam"
	hero_cam.fov = 38.0
	hero_cam.near = 0.04
	arena.add_child(hero_cam)

	await process_frame
	await physics_frame
	await physics_frame

	# 1. Arena overview with HUD
	arena.hud.visible = true
	arena.turret.set_turret_params(0.5, 0.14, 0.0)
	arena.select_camera(1)
	await _snap("%s_01_overview.png" % _tag)

	if _quick:
		# Fast dual-renderer parity shot: pitched hydraulic piston macro + HUD shoulder
		arena.turret.set_turret_params(0.5, 0.90, 0.65)
		arena.hud.visible = false
		arena.select_camera(2)
		await _snap("%s_04_piston_pitched.png" % _tag)
		arena.hud.visible = true
		arena.turret.set_turret_params(0.5, 0.0, 0.0)
		arena.select_camera(0)
		await _snap("%s_02_shoulder_rest.png" % _tag)
		quit(0)
		return

	# 2. Over-shoulder tactical view at rest with HUD & aim dot
	arena.hud.visible = true
	arena.turret.set_turret_params(0.5, 0.0, 0.0)
	arena.select_camera(0)
	await _snap("%s_02_shoulder_rest.png" % _tag)

	# 3. Right-flank hydraulic piston close-up at rest (pitch=0, 300mm stroke)
	arena.hud.visible = false
	arena.turret.set_turret_params(0.5, 0.0, 0.0)
	var pcam: Camera3D = arena.get_node("Cameras/PistonCloseCam") as Camera3D
	pcam.global_position = Vector3(0.96, 0.62, 2.52)
	pcam.look_at(Vector3(0.18, 0.44, 2.40), Vector3.UP)
	arena.select_camera(2)
	await _snap("%s_03_piston_rest.png" % _tag)

	# 4. Right-flank hydraulic piston close-up pitched + recoiled (chrome rod extended, zero ghost AO)
	arena.turret.set_turret_params(0.5, 0.95, 0.70)
	pcam.global_position = Vector3(1.06, 0.76, 2.58)
	pcam.look_at(Vector3(0.18, 0.56, 2.42), Vector3.UP)
	arena.select_camera(2)
	await _snap("%s_04_piston_pitched.png" % _tag)

	# 5. 3/4 turret hero shot under full simultaneous yaw + pitch + recoil
	arena.turret.set_turret_params(0.78, 0.85, 0.85)
	hero_cam.global_position = Vector3(1.55, 1.35, 3.65)
	hero_cam.look_at(Vector3(-0.08, 0.58, 2.48), Vector3.UP)
	hero_cam.current = true
	await _snap("%s_05_turret_3dof.png" % _tag)

	# 6. Firing mid-recoil (tracer beam + muzzle flash + crate hit flash + score 0150)
	arena.hud.visible = true
	arena.reset_arena()
	await physics_frame
	arena.select_camera(0)
	arena.turret.fire_shot(true, 1.0)
	await _snap("%s_06_firing_recoil.png" % _tag)

	# 7. Post-hit Jolt RigidBody3D crate knockback cascade
	arena.turret.manual_recoil_override = false
	for _k: int in range(28):
		await physics_frame
	arena.turret.set_turret_params(0.5, 0.0, 0.0)
	await _snap("%s_07_post_hit_knockback.png" % _tag)

	quit(0)
