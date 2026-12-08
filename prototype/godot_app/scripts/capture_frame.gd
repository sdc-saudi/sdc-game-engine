extends SceneTree
## Renders a 2-pose proof still (rest + pitched) from Godot 4.7.2 via frame_post_draw.

var _ctrl: AnyMachineController
var _out_dir: String = "/home/zerox/Dev/hq/projects/SDC Game Engine/prototype/build"


func _initialize() -> void:
	var packed: PackedScene = load("res://assets/turret_hinge.glb") as PackedScene
	if packed == null:
		push_error("Cannot load turret_hinge.glb")
		quit(1)
		return

	var env := Environment.new()
	env.background_mode = Environment.BG_COLOR
	env.background_color = Color(0.14, 0.16, 0.19)
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.75, 0.80, 0.88)
	env.ambient_light_energy = 0.65
	env.tonemap_mode = Environment.TONE_MAPPER_ACES
	var world_env := WorldEnvironment.new()
	world_env.environment = env
	root.add_child(world_env)

	var key := DirectionalLight3D.new()
	key.light_energy = 2.4
	key.shadow_enabled = true
	key.look_at_from_position(Vector3(1.2, 1.8, 1.4), Vector3(0.05, 0.12, 0.0), Vector3.UP)
	root.add_child(key)

	var rim := DirectionalLight3D.new()
	rim.light_energy = 1.0
	rim.light_color = Color(0.78, 0.88, 1.0)
	rim.look_at_from_position(Vector3(-1.4, 0.9, -1.2), Vector3(0.05, 0.12, 0.0), Vector3.UP)
	root.add_child(rim)

	var floor_mesh := PlaneMesh.new()
	floor_mesh.size = Vector2(2.0, 2.0)
	var floor_mat := StandardMaterial3D.new()
	floor_mat.albedo_color = Color(0.22, 0.24, 0.27)
	floor_mat.roughness = 0.85
	var floor_inst := MeshInstance3D.new()
	floor_inst.mesh = floor_mesh
	floor_inst.material_override = floor_mat
	root.add_child(floor_inst)

	var model: Node3D = packed.instantiate() as Node3D
	root.add_child(model)

	_ctrl = AnyMachineController.new()
	root.add_child(_ctrl)
	_ctrl.bind(model)

	var cam := Camera3D.new()
	cam.fov = 38.0
	cam.current = true
	root.add_child(cam)
	cam.look_at_from_position(Vector3(0.46, 0.40, 0.52), Vector3(0.04, 0.16, 0.0), Vector3.UP)

	_run_captures.call_deferred()


func _run_captures() -> void:
	_ctrl.seek_param("pitch", 0.0)
	await _save_shot("04_godot_rest.png")
	_ctrl.seek_param("pitch", 0.8)
	await _save_shot("04_godot_pitched.png")
	_ctrl.seek_param("yaw", 0.5)
	await _save_shot("04_godot_yawed.png")
	print("GODOT_CAPTURES_OK")
	quit(0)


func _save_shot(filename: String) -> void:
	await process_frame
	await process_frame
	await RenderingServer.frame_post_draw
	var img: Image = root.get_texture().get_image()
	var path: String = _out_dir + "/" + filename
	var err: Error = img.save_png(path)
	if err != OK:
		push_error("Failed saving %s (err=%d)" % [path, err])
