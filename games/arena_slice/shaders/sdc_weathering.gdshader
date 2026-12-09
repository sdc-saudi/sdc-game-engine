shader_type spatial;
render_mode blend_mix, depth_draw_opaque, cull_back, diffuse_burley, specular_schlick_ggx;

// Dual-renderer (Forward Plus + GL Compatibility / WebGL2) PBR weathering shader.
// Layers world-space triplanar micro-grain, top-face dust, and baked-AO cavity grime
// over Hullyeah Tier-1 / Cycles Tier-2 glTF PBR maps without Forward+-only features.

group_uniforms baked_maps;
uniform bool has_albedo_tex = false;
uniform sampler2D albedo_tex : source_color, filter_linear_mipmap, repeat_enable;
uniform vec4 albedo_tint : source_color = vec4(1.0, 1.0, 1.0, 1.0);

uniform bool has_orm_tex = false;
uniform sampler2D orm_tex : hint_default_white, filter_linear_mipmap, repeat_enable;
uniform float roughness_scale : hint_range(0.0, 2.0) = 1.0;
uniform float metallic_scale : hint_range(0.0, 2.0) = 1.0;
uniform float ao_strength : hint_range(0.0, 1.0) = 1.0;

uniform bool has_normal_tex = false;
uniform sampler2D normal_tex : hint_normal, filter_linear_mipmap, repeat_enable;
uniform float normal_strength : hint_range(0.0, 2.0) = 1.0;

group_uniforms weathering;
uniform float grain_scale : hint_range(0.5, 48.0) = 7.5;
uniform float grain_albedo_amt : hint_range(0.0, 0.25) = 0.055;
uniform float grain_rough_amt : hint_range(0.0, 0.35) = 0.11;

uniform vec3 dust_color : source_color = vec3(0.45, 0.46, 0.48);
uniform float dust_strength : hint_range(0.0, 0.65) = 0.14;
uniform float dust_slope_min : hint_range(0.0, 0.99) = 0.62;

uniform vec3 grime_color : source_color = vec3(0.11, 0.10, 0.09);
uniform float grime_strength : hint_range(0.0, 0.8) = 0.28;

uniform float ridge_polish_amt : hint_range(0.0, 0.35) = 0.06;

group_uniforms feedback;
uniform vec3 flash_color : source_color = vec3(1.0, 0.78, 0.36);
uniform float flash_amount : hint_range(0.0, 1.0) = 0.0;

varying vec3 v_world_pos;
varying vec3 v_world_nrm;

float _hash21(vec2 p) {
	vec2 q = fract(p * vec2(123.34, 456.21));
	q += dot(q, q + 45.32);
	return fract(q.x * q.y);
}

float _value_noise(vec2 p) {
	vec2 i = floor(p);
	vec2 f = fract(p);
	vec2 u = f * f * (3.0 - 2.0 * f);
	float a = _hash21(i + vec2(0.0, 0.0));
	float b = _hash21(i + vec2(1.0, 0.0));
	float c = _hash21(i + vec2(0.0, 1.0));
	float d = _hash21(i + vec2(1.0, 1.0));
	return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

float _fbm2(vec2 p) {
	float v = 0.65 * _value_noise(p);
	v += 0.35 * _value_noise(p * 2.13 + vec2(17.4, -9.2));
	return v;
}

float _triplanar_noise(vec3 wp, vec3 wn, float freq) {
	vec3 w = pow(max(abs(wn), vec3(0.0001)), vec3(4.0));
	w /= max(w.x + w.y + w.z, 0.0001);
	float nx = _fbm2(wp.zy * freq);
	float ny = _fbm2(wp.xz * freq);
	float nz = _fbm2(wp.xy * freq);
	return nx * w.x + ny * w.y + nz * w.z;
}

void vertex() {
	v_world_pos = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
	v_world_nrm = normalize((MODEL_MATRIX * vec4(NORMAL, 0.0)).xyz);
}

void fragment() {
	vec3 base_col = albedo_tint.rgb;
	if (has_albedo_tex) {
		base_col *= texture(albedo_tex, UV).rgb;
	}

	float baked_ao = 1.0;
	float rough = clamp(roughness_scale, 0.04, 1.0);
	float metal = clamp(metallic_scale, 0.0, 1.0);
	if (has_orm_tex) {
		vec3 orm = texture(orm_tex, UV).rgb;
		baked_ao = orm.r;
		rough = clamp(orm.g * roughness_scale, 0.04, 1.0);
		metal = clamp(orm.b * metallic_scale, 0.0, 1.0);
	}

	vec3 wn = normalize(v_world_nrm);
	float n_fine = _triplanar_noise(v_world_pos, wn, grain_scale);
	float n_broad = _triplanar_noise(v_world_pos + vec3(3.1, 7.4, -2.6), wn, grain_scale * 0.24);
	float grain_signed = (n_fine - 0.5) * 2.0;

	// Cavity grime weighted by baked AO (protects bright isolated-AO chrome rods!).
	float cavity = clamp((0.82 - baked_ao) / 0.65, 0.0, 1.0);
	float grime_mask = cavity * grime_strength * (0.65 + 0.7 * n_broad);

	// Subtle world-up dust accumulation; reduced on high-polish chrome (rough < 0.22).
	float chrome_guard = smoothstep(0.16, 0.30, rough);
	float up_factor = smoothstep(dust_slope_min, 0.98, wn.y);
	float dust_mask = up_factor * dust_strength * (0.45 + 0.9 * n_broad) * chrome_guard;

	// Subtle ridge polish on high-AO metallic surfaces.
	float ridge = smoothstep(0.84, 0.98, baked_ao) * metal;

	vec3 col = base_col * (1.0 + grain_signed * grain_albedo_amt * chrome_guard);
	col = mix(col, grime_color, grime_mask);
	col = mix(col, dust_color, dust_mask);

	float out_rough = rough + grain_signed * grain_rough_amt * chrome_guard;
	out_rough += grime_mask * 0.25 + dust_mask * 0.32 - ridge * ridge_polish_amt;
	out_rough = clamp(out_rough, 0.08, 0.96);

	float out_metal = clamp(metal * (1.0 - dust_mask * 0.75) * (1.0 - grime_mask * 0.55), 0.0, 1.0);

	ALBEDO = col;
	ROUGHNESS = out_rough;
	METALLIC = out_metal;
	AO = mix(1.0, baked_ao, ao_strength);
	AO_LIGHT_AFFECT = 0.45;

	if (has_normal_tex) {
		NORMAL_MAP = texture(normal_tex, UV).rgb;
		NORMAL_MAP_DEPTH = normal_strength;
	}

	if (flash_amount > 0.001) {
		EMISSION = flash_color * (flash_amount * 0.95);
	}
}
