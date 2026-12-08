class_name WeatheringHelper
extends RefCounted
## Upgrades imported glTF `StandardMaterial3D` surfaces to `sdc_weathering.gdshader`
## while preserving Hullyeah's embedded PNG Albedo, ORM (R=AO, G=Rough, B=Metal),
## and tangent-space Normal maps across both Forward Plus and GL Compatibility.

const WEATHERING_SHADER: Shader = preload("res://shaders/sdc_weathering.gdshader")


static func apply_to_tree(
	root: Node,
	dust_strength: float = 0.14,
	grime_strength: float = 0.26,
	grain_scale: float = 7.5,
	grain_albedo_amt: float = 0.055,
	make_unique: bool = false,
) -> Array[ShaderMaterial]:
	var created: Array[ShaderMaterial] = []
	var cache: Dictionary = {}
	var stack: Array[Node] = [root]
	while not stack.is_empty():
		var cur: Node = stack.pop_back()
		if cur is MeshInstance3D:
			var mi: MeshInstance3D = cur as MeshInstance3D
			var mesh: Mesh = mi.mesh
			if mesh != null:
				for s_idx: int in range(mesh.get_surface_count()):
					var src: Material = mi.get_active_material(s_idx)
					if src is StandardMaterial3D:
						var std: StandardMaterial3D = src as StandardMaterial3D
						if std.emission_enabled and std.emission.get_luminance() > 0.2:
							continue
						var key: int = std.get_instance_id()
						var smat: ShaderMaterial
						if not make_unique and cache.has(key):
							smat = cache[key] as ShaderMaterial
						else:
							smat = _build_shader_mat(
								std,
								dust_strength,
								grime_strength,
								grain_scale,
								grain_albedo_amt
							)
							if not make_unique:
								cache[key] = smat
						mi.set_surface_override_material(s_idx, smat)
						created.append(smat)
		for ch: Node in cur.get_children():
			stack.append(ch)
	return created


static func _build_shader_mat(
	std: StandardMaterial3D,
	dust_strength: float,
	grime_strength: float,
	grain_scale: float,
	grain_albedo_amt: float,
) -> ShaderMaterial:
	var smat := ShaderMaterial.new()
	smat.shader = WEATHERING_SHADER
	smat.set_shader_parameter("albedo_tint", std.albedo_color)
	if std.albedo_texture != null:
		smat.set_shader_parameter("has_albedo_tex", true)
		smat.set_shader_parameter("albedo_tex", std.albedo_texture)
	else:
		smat.set_shader_parameter("has_albedo_tex", false)

	var orm: Texture2D = std.roughness_texture
	if orm == null:
		orm = std.ao_texture
	if orm == null:
		orm = std.metallic_texture
	if orm != null:
		smat.set_shader_parameter("has_orm_tex", true)
		smat.set_shader_parameter("orm_tex", orm)
	else:
		smat.set_shader_parameter("has_orm_tex", false)

	smat.set_shader_parameter("roughness_scale", std.roughness)
	smat.set_shader_parameter("metallic_scale", std.metallic)
	smat.set_shader_parameter("ao_strength", 1.0)

	if std.normal_enabled and std.normal_texture != null:
		smat.set_shader_parameter("has_normal_tex", true)
		smat.set_shader_parameter("normal_tex", std.normal_texture)
		smat.set_shader_parameter("normal_strength", std.normal_scale)
	else:
		smat.set_shader_parameter("has_normal_tex", false)

	smat.set_shader_parameter("dust_strength", dust_strength)
	smat.set_shader_parameter("grime_strength", grime_strength)
	smat.set_shader_parameter("grain_scale", grain_scale)
	smat.set_shader_parameter("grain_albedo_amt", grain_albedo_amt)
	return smat
