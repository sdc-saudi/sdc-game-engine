@tool
extends EditorScenePostImport
## SDC AnyMachine GLB post-import processor for Godot 4.7.2 (Jolt Physics 3D).
##
## Upgrades `StaticBody3D` collision bodies attached to animated bones (under
## `BoneAttachment3D`) or carrying `sdc_collider` extras into `AnimatableBody3D`
## (`sync_to_physics = false`) with configured collision layers & masks, so Jolt
## Physics transfers clean velocity impulses when articulated links move.


func _post_import(scene: Node) -> Object:
	var manifest: Dictionary = _find_manifest(scene)
	var default_layer: int = int(manifest.get("collision_layer", 1))
	var default_mask: int = int(manifest.get("collision_mask", 1))
	var root_link: String = str(manifest.get("root_link", ""))
	var is_articulated: bool = str(manifest.get("kind", "static")) == "articulated"

	var to_upgrade: Array[StaticBody3D] = []
	var stack: Array[Node] = [scene]
	while not stack.is_empty():
		var cur: Node = stack.pop_back()
		if cur is StaticBody3D and not (cur is AnimatableBody3D):
			var parent_node: Node = cur.get_parent()
			var owner_bone: String = ""
			if parent_node is BoneAttachment3D:
				owner_bone = String((parent_node as BoneAttachment3D).bone_name)
			elif cur.has_meta("extras"):
				var ex: Variant = cur.get_meta("extras")
				if ex is Dictionary:
					owner_bone = str((ex as Dictionary).get("owner_bone", ""))
			# Apply layer/mask to all imported bodies; upgrade moving non-root links.
			cur.collision_layer = default_layer
			cur.collision_mask = default_mask
			if is_articulated and owner_bone != "" and owner_bone != root_link:
				to_upgrade.append(cur as StaticBody3D)
		for ch: Node in cur.get_children():
			stack.append(ch)

	for sb: StaticBody3D in to_upgrade:
		var parent_node: Node = sb.get_parent()
		if parent_node == null:
			continue
		var anim_body := AnimatableBody3D.new()
		anim_body.name = sb.name + "_anim"
		anim_body.transform = sb.transform
		anim_body.collision_layer = sb.collision_layer
		anim_body.collision_mask = sb.collision_mask
		anim_body.sync_to_physics = false
		if sb.has_meta("extras"):
			anim_body.set_meta("extras", sb.get_meta("extras"))
		var orig_name: String = sb.name
		parent_node.add_child(anim_body)
		anim_body.owner = scene
		var children_copy: Array[Node] = sb.get_children().duplicate()
		for ch: Node in children_copy:
			sb.remove_child(ch)
			anim_body.add_child(ch)
			ch.owner = scene
		parent_node.remove_child(sb)
		sb.free()
		anim_body.name = orig_name

	return scene


func _find_manifest(node: Node) -> Dictionary:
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
		var found: Dictionary = _find_manifest(ch)
		if not found.is_empty():
			return found
	return {}
