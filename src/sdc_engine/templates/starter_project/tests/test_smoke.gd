extends SceneTree
## Minimal headless smoke test scaffolded by `sdc init`.
## Avoids bare `assert()` calls so headless CI never hangs on failure.

var _errors: Array[String] = []


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	var packed: PackedScene = load("res://scenes/main.tscn") as PackedScene
	if packed == null:
		_errors.append("Failed loading res://scenes/main.tscn")
		_finish()
		return
	var inst: Node = packed.instantiate()
	if inst == null:
		_errors.append("Failed instantiating res://scenes/main.tscn")
		_finish()
		return
	root.add_child(inst)
	await process_frame
	await physics_frame
	var sh: Shader = load("res://shaders/sdc_weathering.gdshader") as Shader
	if sh == null:
		_errors.append("Failed loading res://shaders/sdc_weathering.gdshader")
	_finish()


func _finish() -> void:
	var report: Dictionary = {"ok": _errors.is_empty(), "errors": _errors}
	print("SDC_STARTER_TEST_JSON:" + JSON.stringify(report))
	quit(0 if _errors.is_empty() else 1)
