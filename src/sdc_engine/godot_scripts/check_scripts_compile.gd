extends SceneTree
## Autoload-safe full GDScript compilation checker for Godot 4.7+.
##
## Unlike `godot --check-only` (which skips autoloads and global class caches),
## running under `SceneTree` initializes project autoloads and loads every
## first-party `.gd` file outside `addons/` and `.godot/`.


func _initialize() -> void:
	_run.call_deferred()


func _run() -> void:
	var checked: Array[String] = []
	var failed: Array[String] = []
	_walk("res://", checked, failed)
	var report: Dictionary = {
		"ok": failed.is_empty(),
		"scripts_checked": checked.size(),
		"failed": failed,
	}
	print("SDC_COMPILE_JSON:" + JSON.stringify(report))
	quit(0 if failed.is_empty() else 1)


func _walk(dir_path: String, checked: Array[String], failed: Array[String]) -> void:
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
		elif entry.ends_with(".gd"):
			var res: Resource = ResourceLoader.load(full, "GDScript")
			if res == null:
				failed.append(full)
			else:
				checked.append(full)
		entry = d.get_next()
	d.list_dir_end()
