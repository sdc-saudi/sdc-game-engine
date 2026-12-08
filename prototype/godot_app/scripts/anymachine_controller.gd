class_name AnyMachineController
extends Node
## Drives AnyMachine 0..1 normalized glTF parameter clips via `seek(t = value)`.

var anim_player: AnimationPlayer
var manifest: Dictionary = {}
var _values: Dictionary = {}


func bind(model_root: Node) -> bool:
	anim_player = _find_animation_player(model_root)
	if anim_player == null:
		return false
	manifest = _extract_manifest(model_root)
	var params: Dictionary = manifest.get("params", {})
	for key: String in params.keys():
		var spec: Dictionary = params[key]
		_values[key] = float(spec.get("default", 0.0))
	return true


func seek_param(param_name: String, raw_value: float) -> float:
	if anim_player == null:
		push_error("AnyMachineController: not bound to an AnimationPlayer")
		return 0.0
	var clamped: float = clampf(raw_value, 0.0, 1.0)
	var params: Dictionary = manifest.get("params", {})
	var clip_name: String = param_name + "_param"
	var duration: float = 1.0
	if params.has(param_name):
		var spec: Dictionary = params[param_name]
		clip_name = str(spec.get("clip", clip_name))
		duration = float(spec.get("duration", 1.0))
	if not anim_player.has_animation(clip_name):
		push_error("AnyMachineController: missing animation '%s'" % clip_name)
		return clamped
	anim_player.assigned_animation = clip_name
	anim_player.seek(clamped * duration, true)
	anim_player.stop(true)
	_values[param_name] = clamped
	return clamped


func get_param(param_name: String) -> float:
	return float(_values.get(param_name, 0.0))


func _find_animation_player(node: Node) -> AnimationPlayer:
	if node is AnimationPlayer:
		return node as AnimationPlayer
	for child: Node in node.get_children():
		var found: AnimationPlayer = _find_animation_player(child)
		if found != null:
			return found
	return null


func _extract_manifest(node: Node) -> Dictionary:
	if node.has_meta("extras"):
		var extras: Variant = node.get_meta("extras")
		if extras is Dictionary and (extras as Dictionary).has("anymachine"):
			var raw: Variant = (extras as Dictionary)["anymachine"]
			if raw is String:
				var parsed: Variant = JSON.parse_string(raw as String)
				if parsed is Dictionary:
					return parsed as Dictionary
			elif raw is Dictionary:
				return raw as Dictionary
	for child: Node in node.get_children():
		var found: Dictionary = _extract_manifest(child)
		if not found.is_empty():
			return found
	return {}
