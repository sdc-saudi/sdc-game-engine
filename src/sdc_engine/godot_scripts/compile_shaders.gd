extends SceneTree
## Forces lazy compilation of every first-party `.gdshader` file headlessly.
##
## Godot normally delays shader compilation until a material enters the view;
## calling `shader.get_shader_uniform_list()` triggers the shader preprocessor
## and parser so `SHADER ERROR:` lines surface deterministically in CI.


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	var checked: Array[Dictionary] = []
	var failed: Array[String] = []
	_walk("res://", checked, failed)
	var report: Dictionary = {
		"ok": failed.is_empty(),
		"shaders_checked": checked.size(),
		"shaders": checked,
		"failed": failed,
	}
	print("SDC_SHADERS_JSON:" + JSON.stringify(report))
	quit(0 if failed.is_empty() else 1)


func _walk(dir_path: String, checked: Array[Dictionary], failed: Array[String]) -> void:
	var d: DirAccess = DirAccess.open(dir_path)
	if d == null:
		return
	d.list_dir_begin()
	var entry: String = d.get_next()
	while entry != "":
		if entry.begins_with("."):
			entry = d.get_next()
			continue
		var full: String = dir_path.path_join(entry)
		if d.current_is_dir():
			if entry != "addons" and entry != "exports" and entry != "build":
				_walk(full, checked, failed)
		elif entry.ends_with(".gdshader"):
			var sh: Shader = ResourceLoader.load(full, "Shader") as Shader
			if sh == null:
				failed.append(full)
			else:
				var uniforms: Array = sh.get_shader_uniform_list(true)
				checked.append({"path": full, "uniforms": uniforms.size()})
		entry = d.get_next()
	d.list_dir_end()
