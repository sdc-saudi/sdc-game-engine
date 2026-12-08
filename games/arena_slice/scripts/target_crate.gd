class_name TargetCrate
extends RigidBody3D
## Destructible / knockback industrial target crate powered by Jolt Physics 3D.
##
## Dogfoods Hullyeah's imported `-convcolonly` convex hull shapes by promoting
## them from the nested `target_crate.glb` instance directly onto this
## `RigidBody3D`, avoiding nested `StaticBody3D` conflicts.

signal hit_recorded(crate: TargetCrate, points: int, first_hit: bool)

@export var crate_id: String = "crate"
@export var hit_points: int = 100
@export var first_hit_bonus: int = 50
@export var crate_mass_kg: float = 14.0

var hit_count: int = 0
var _spawn_transform: Transform3D = Transform3D.IDENTITY
var _shader_mats: Array[ShaderMaterial] = []
var _flash_level: float = 0.0

@onready var _visual_root: Node3D = $VisualRoot


func _ready() -> void:
	mass = crate_mass_kg
	collision_layer = 4
	collision_mask = 1 | 2 | 4
	can_sleep = true
	contact_monitor = false
	linear_damp = 0.18
	angular_damp = 0.25
	_spawn_transform = global_transform

	_promote_imported_convex_hulls()
	_shader_mats = WeatheringHelper.apply_to_tree(
		_visual_root,
		0.10,
		0.24,
		6.5,
		0.05,
		true,
	)


func _process(delta: float) -> void:
	if _flash_level > 0.0:
		_flash_level = maxf(0.0, _flash_level - delta * 3.8)
		_set_flash(_flash_level)


func register_hit(impulse_world: Vector3, hit_point_world: Vector3) -> int:
	sleeping = false
	var offset: Vector3 = hit_point_world - global_position
	apply_impulse(impulse_world, offset)
	var is_first: bool = hit_count == 0
	hit_count += 1
	var pts: int = hit_points + (first_hit_bonus if is_first else 0)
	_flash_level = 1.0
	_set_flash(1.0)
	hit_recorded.emit(self, pts, is_first)
	return pts


func reset_crate() -> void:
	hit_count = 0
	_flash_level = 0.0
	_set_flash(0.0)
	linear_velocity = Vector3.ZERO
	angular_velocity = Vector3.ZERO
	global_transform = _spawn_transform
	sleeping = false


func _set_flash(amount: float) -> void:
	for smat: ShaderMaterial in _shader_mats:
		smat.set_shader_parameter("flash_amount", amount)


func _promote_imported_convex_hulls() -> void:
	var static_bodies: Array[StaticBody3D] = []
	var stack: Array[Node] = [_visual_root]
	while not stack.is_empty():
		var cur: Node = stack.pop_back()
		if cur is StaticBody3D:
			static_bodies.append(cur as StaticBody3D)
		for ch: Node in cur.get_children():
			stack.append(ch)

	var promoted_count: int = 0
	for sb: StaticBody3D in static_bodies:
		for ch: Node in sb.get_children():
			if ch is CollisionShape3D:
				var src_cs: CollisionShape3D = ch as CollisionShape3D
				if src_cs.shape != null:
					var dup_cs := CollisionShape3D.new()
					dup_cs.name = "Hull_" + str(promoted_count)
					dup_cs.shape = src_cs.shape
					var rel_xf: Transform3D = (
						global_transform.affine_inverse() * src_cs.global_transform
					)
					dup_cs.transform = rel_xf
					add_child(dup_cs)
					promoted_count += 1
		var p: Node = sb.get_parent()
		if p != null:
			p.remove_child(sb)
		sb.queue_free()

	if promoted_count == 0:
		var fallback := CollisionShape3D.new()
		fallback.name = "FallbackBox"
		var box := BoxShape3D.new()
		box.size = Vector3(0.78, 0.78, 0.78)
		fallback.shape = box
		fallback.position = Vector3(0.0, 0.39, 0.0)
		add_child(fallback)
