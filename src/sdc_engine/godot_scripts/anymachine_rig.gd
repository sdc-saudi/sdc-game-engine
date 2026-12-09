class_name AnyMachineRig
extends Node
## Universal runtime controller for SDC AnyMachine glTF assets in Godot 4.7.2.
##
## Supports BOTH:
##   - Mode B (`skeleton`): constructs an `AnimationTree` (`AnimationNodeBlendTree`)
##     chaining sparse single-parameter `0..1` clips via bone-filtered `Blend2`
##     nodes so arbitrary hinges & sliders (`yaw`, `pitch`, `recoil`, ...) compose
##     simultaneously with exact local transforms.
##   - Mode A (`flat`): seeks individual clips on `AnimationPlayer`.

var model_root: Node3D
var skeleton: Skeleton3D
var anim_player: AnimationPlayer
var anim_tree: AnimationTree
var manifest: Dictionary = {}
var splice_mode: String = "flat"

var _param_values: Dictionary = {}
var _param_order: Array[String] = []
var _seek_params: Dictionary = {}
var _tree_ready: bool = false


func bind(target_root: Node3D) -> bool:
	model_root = target_root
	anim_player = _find_node_of_type(target_root, "AnimationPlayer") as AnimationPlayer
	skeleton = _find_node_of_type(target_root, "Skeleton3D") as Skeleton3D
	if anim_player == null:
		return false

	manifest = _extract_manifest(target_root)
	splice_mode = str(manifest.get("splice_mode", "skeleton" if skeleton != null else "flat"))
	var params: Dictionary = manifest.get("params", {})
	_param_order.clear()
	_param_values.clear()
	for key_v: Variant in params.keys():
		var key: String = str(key_v)
		var spec: Dictionary = params[key]
		_param_order.append(key)
		_param_values[key] = clampf(float(spec.get("default", 0.0)), 0.0, 1.0)
	_param_order.sort()

	if splice_mode == "skeleton" and skeleton != null and not _param_order.is_empty():
		_build_blend_tree(params)
		apply_all_params()
	return true


func set_param(param_name: String, raw_value: float, apply_now: bool = true) -> float:
	var safe_val: float = raw_value if is_finite(raw_value) else 0.0
	var clamped: float = clampf(safe_val, 0.0, 1.0)
	var params: Dictionary = manifest.get("params", {})
	if params.has(param_name):
		var spec: Dictionary = params[param_name]
		var reqs: Dictionary = spec.get("requires", {})
		for req_k_v: Variant in reqs.keys():
			var req_k: String = str(req_k_v)
			var req_val: float = float(reqs[req_k])
			if absf(get_param(req_k) - req_val) > 0.01:
				push_warning(
					"AnyMachineRig: param '%s' expects '%s'==%.2f (got %.2f)"
					% [param_name, req_k, req_val, get_param(req_k)]
				)
	_param_values[param_name] = clamped

	if not apply_now:
		return clamped
	if _tree_ready and anim_tree != null:
		_push_tree_seek(param_name, clamped)
		anim_tree.advance(0.0)
	elif anim_player != null:
		_seek_flat(param_name, clamped)
	return clamped


func set_params(values: Dictionary) -> void:
	for k_v: Variant in values.keys():
		var k: String = str(k_v)
		set_param(k, float(values[k]), false)
	apply_all_params()


func apply_all_params() -> void:
	if _tree_ready and anim_tree != null:
		for pname: String in _param_order:
			_push_tree_seek(pname, get_param(pname))
		anim_tree.advance(0.0)
	elif anim_player != null and not _param_order.is_empty():
		var first: String = _param_order[0]
		_seek_flat(first, get_param(first))


func get_param(param_name: String) -> float:
	return float(_param_values.get(param_name, 0.0))


func play_cycle(cycle_name: String) -> bool:
	if anim_player == null or not anim_player.has_animation(cycle_name):
		return false
	if anim_tree != null:
		anim_tree.active = false
	anim_player.play(cycle_name)
	return true


func resume_params() -> void:
	if anim_player != null:
		anim_player.stop(false)
	if _tree_ready and anim_tree != null:
		anim_tree.active = true
		apply_all_params()


func _build_blend_tree(params: Dictionary) -> void:
	if anim_tree != null:
		anim_tree.queue_free()
	anim_tree = AnimationTree.new()
	anim_tree.name = "AnyMachineBlendTree"
	model_root.add_child(anim_tree)
	anim_tree.root_node = anim_tree.get_path_to(anim_player.get_node(anim_player.root_node))
	anim_tree.anim_player = anim_tree.get_path_to(anim_player)
	anim_tree.callback_mode_process = AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL

	var bt := AnimationNodeBlendTree.new()
	_seek_params.clear()
	var prev_node_name: String = ""

	for i: int in range(_param_order.size()):
		var pname: String = _param_order[i]
		var spec: Dictionary = params[pname]
		var clip_name: String = str(spec.get("clip", pname + "_param"))
		if not anim_player.has_animation(clip_name):
			push_error("AnyMachineRig: missing clip '%s' for param '%s'" % [clip_name, pname])
			continue

		var anim_node := AnimationNodeAnimation.new()
		anim_node.animation = StringName(clip_name)
		var an_id: String = "anim_" + pname
		bt.add_node(StringName(an_id), anim_node, Vector2(0.0, float(i) * 140.0))

		var scale_node := AnimationNodeTimeScale.new()
		var sc_id: String = "scale_" + pname
		bt.add_node(StringName(sc_id), scale_node, Vector2(200.0, float(i) * 140.0))
		bt.connect_node(StringName(sc_id), 0, StringName(an_id))

		var seek_node := AnimationNodeTimeSeek.new()
		seek_node.explicit_elapse = true
		var sk_id: String = "seek_" + pname
		bt.add_node(StringName(sk_id), seek_node, Vector2(400.0, float(i) * 140.0))
		bt.connect_node(StringName(sk_id), 0, StringName(sc_id))
		_seek_params[pname] = {
			"seek_prop": "parameters/" + sk_id + "/seek_request",
			"scale_prop": "parameters/" + sc_id + "/scale",
			"duration": float(spec.get("duration", 1.0)),
		}

		if prev_node_name == "":
			prev_node_name = sk_id
		else:
			var blend := AnimationNodeBlend2.new()
			blend.filter_enabled = true
			var target_bones: Array[String] = _resolve_param_bones(spec)
			var anim_res: Animation = anim_player.get_animation(clip_name)
			var filtered_any: bool = false
			for t_idx: int in range(anim_res.get_track_count()):
				var tpath: NodePath = anim_res.track_get_path(t_idx)
				var subname: String = tpath.get_concatenated_subnames()
				# Godot's glTF importer pads rest-pose tracks onto sibling bones;
				# filter strictly to the parameter's owned bone(s) (incl. spanning pistons).
				if target_bones.is_empty() or target_bones.has(subname):
					blend.set_filter_path(tpath, true)
					filtered_any = true
			if not filtered_any:
				for t_idx: int in range(anim_res.get_track_count()):
					blend.set_filter_path(anim_res.track_get_path(t_idx), true)
			var bl_id: String = "blend_" + pname
			bt.add_node(StringName(bl_id), blend, Vector2(600.0 + float(i) * 180.0, 0.0))
			bt.connect_node(StringName(bl_id), 0, StringName(prev_node_name))
			bt.connect_node(StringName(bl_id), 1, StringName(sk_id))
			prev_node_name = bl_id

	if prev_node_name == "":
		_tree_ready = false
		return

	bt.connect_node(&"output", 0, StringName(prev_node_name))
	anim_tree.tree_root = bt
	anim_tree.active = true

	for i: int in range(_param_order.size()):
		var pname: String = _param_order[i]
		if _seek_params.has(pname):
			var info: Dictionary = _seek_params[pname]
			anim_tree.set(str(info["scale_prop"]), 0.0)
			if i > 0:
				anim_tree.set("parameters/blend_" + pname + "/blend_amount", 1.0)
	_tree_ready = true


func _resolve_param_bones(spec: Dictionary) -> Array[String]:
	var out: Array[String] = []
	var raw_bones: Variant = spec.get("bones", [])
	if raw_bones is Array:
		for entry: Variant in (raw_bones as Array):
			var bname: String = str(entry)
			if bname != "" and not out.has(bname):
				out.append(bname)
	var legacy_bone: String = str(spec.get("bone", ""))
	if legacy_bone != "" and not out.has(legacy_bone):
		out.append(legacy_bone)
	return out


func _push_tree_seek(param_name: String, norm_val: float) -> void:
	if not _seek_params.has(param_name):
		return
	var info: Dictionary = _seek_params[param_name]
	var dur: float = float(info["duration"])
	anim_tree.set(str(info["seek_prop"]), norm_val * dur)


func _seek_flat(param_name: String, norm_val: float) -> void:
	var params: Dictionary = manifest.get("params", {})
	var clip_name: String = param_name + "_param"
	var dur: float = 1.0
	if params.has(param_name):
		var spec: Dictionary = params[param_name]
		clip_name = str(spec.get("clip", clip_name))
		dur = float(spec.get("duration", 1.0))
	if not anim_player.has_animation(clip_name):
		push_error("AnyMachineRig: missing animation '%s'" % clip_name)
		return
	anim_player.assigned_animation = clip_name
	anim_player.seek(norm_val * dur, true)
	anim_player.stop(true)


func _find_node_of_type(node: Node, type_name: String) -> Node:
	if node.get_class() == type_name:
		return node
	for ch: Node in node.get_children():
		var found: Node = _find_node_of_type(ch, type_name)
		if found != null:
			return found
	return null


func _extract_manifest(node: Node) -> Dictionary:
	if node.has_meta("extras"):
		var ex: Variant = node.get_meta("extras")
		if ex is Dictionary and (ex as Dictionary).has("anymachine"):
			var raw: Variant = (ex as Dictionary)["anymachine"]
			if raw is String:
				var parsed: Variant = JSON.parse_string(raw as String)
				if parsed is Dictionary:
					return parsed as Dictionary
			elif raw is Dictionary:
				return raw as Dictionary
	for ch: Node in node.get_children():
		var found: Dictionary = _extract_manifest(ch)
		if not found.is_empty():
			return found
	return {}
