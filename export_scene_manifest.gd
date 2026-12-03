extends SceneTree
## Read a trusted Godot project with the desktop editor's resource loader.
## Usage:
## godot --headless --path PROJECT --script /path/export_scene_manifest.gd \
##   -- res://scene.tscn /path/scene.json
##
## The instantiated tree stays detached, so _enter_tree and _ready do not run.
## Loading and instantiating resources can still run script initialization.

func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() != 2:
		push_error("Expected a res:// scene path and an output JSON path.")
		quit(2)
		return
	for translation_path in ProjectSettings.get_setting("internationalization/locale/translations", []):
		var translation = load(translation_path) as Translation
		if translation != null: TranslationServer.add_translation(translation)
	var packed := ResourceLoader.load(args[0], "PackedScene") as PackedScene
	if packed == null or not packed.can_instantiate():
		push_error("Cannot load scene: " + args[0])
		quit(1)
		return

	var detached := packed.instantiate()
	if detached == null:
		push_error("Cannot instantiate scene: " + args[0])
		quit(1)
		return

	var nodes: Array[Dictionary] = []
	var animations: Array[Dictionary] = []
	var connections: Array[Dictionary] = []
	collect_tree(detached, detached, nodes, animations, connections)
	var resources: Array[Dictionary] = []
	collect_scene_states(packed, resources, {})
	detached.free()

	var file := FileAccess.open(args[1], FileAccess.WRITE)
	if file == null:
		push_error("Cannot open manifest: " + args[1])
		quit(1)
		return
	var manifest := {
		"version": 1,
		"godot": Engine.get_version_info().string,
		"source": args[0],
		"nodes": nodes,
		"animations": animations,
		"connections": connections,
		"audio_buses": describe_audio_buses(),
		"audio_low_pass": describe_audio_low_pass(),
		"audio_server_properties": describe_audio_server_properties(),
		"project_settings": describe_project_settings(),
		"scene_states": resources,
	}
	file.store_string(JSON.stringify(manifest, "\t", true, true) + "\n")
	var error := file.get_error()
	file.close()
	quit(0 if error == OK else 1)


func describe_project_settings() -> Dictionary:
	var result: Dictionary = {}
	for property in ProjectSettings.get_property_list():
		if not ProjectSettings.has_setting(property.name):
			continue
		var value: Variant = ProjectSettings.get_setting(property.name)
		match typeof(value):
			TYPE_BOOL, TYPE_INT, TYPE_FLOAT, TYPE_STRING, TYPE_STRING_NAME, TYPE_VECTOR2, TYPE_VECTOR3:
				result[property.name] = describe_value(value)
	return result


func describe_audio_server_properties() -> Array[Dictionary]:
	var result: Array[Dictionary] = []
	for property in AudioServer.get_property_list():
		result.append({
			"name": str(property.name),
			"class_name": str(property.class_name),
			"hint_string": property.hint_string,
			"type": property.type,
			"hint": property.hint,
			"usage": property.usage,
		})
	return result


func describe_audio_low_pass() -> Array[Dictionary]:
	var filters: Array[Dictionary] = []
	for bus in AudioServer.bus_count:
		for slot in AudioServer.get_bus_effect_count(bus):
			var effect := AudioServer.get_bus_effect(bus, slot) as AudioEffectLowPassFilter
			if effect == null or effect.db != AudioEffectFilter.FILTER_6DB:
				continue
			filters.append({
				"bus": bus,
				"slot": slot,
				"cutoff": effect.cutoff_hz,
				"resonance": effect.resonance,
				"enabled": AudioServer.is_bus_effect_enabled(bus, slot) and not AudioServer.is_bus_bypassing_effects(bus),
			})
	return filters


func describe_audio_buses() -> Array[Dictionary]:
	var buses: Array[Dictionary] = []
	for index in AudioServer.bus_count:
		buses.append({
			"name": AudioServer.get_bus_name(index),
			"send": AudioServer.get_bus_send(index) if index else "",
			"volume_db": AudioServer.get_bus_volume_db(index),
			"mute": AudioServer.is_bus_mute(index),
		})
	return buses


func describe_speaker(node: Node) -> Variant:
	if not (node is AudioStreamPlayer or node is AudioStreamPlayer2D or node is AudioStreamPlayer3D): return null
	var looping = false
	if node.stream is AudioStreamOggVorbis or node.stream is AudioStreamMP3:
		looping = node.stream.loop
	elif node.stream is AudioStreamWAV:
		looping = node.stream.loop_mode != AudioStreamWAV.LOOP_DISABLED
	for property in node.get_property_list():
		if property.name == "parameters/looping":
			looping = (node.get(property.name) == true)
			break
	return {"stream_path": node.stream.resource_path if node.stream else "", "volume_db": node.volume_db,
			"pitch_scale": node.pitch_scale, "bus": str(node.bus), "autoplay": node.autoplay,
			"looping": looping, "max_polyphony": node.max_polyphony}


func collect_tree(root: Node, node: Node, nodes: Array[Dictionary],
		animations: Array[Dictionary], connections: Array[Dictionary]) -> void:
	var script: Script = node.get_script()
	var path := str(root.get_path_to(node))
	var exports := {}
	if script != null:
		for property in script.get_script_property_list():
			if property.usage & PROPERTY_USAGE_EDITOR and property.usage & PROPERTY_USAGE_STORAGE:
				exports[property.name] = describe_value(node.get(property.name), root)
	nodes.append({
		"path": path,
		"type": node.get_class(),
		"script": script.resource_path if script != null else "",
		"scene": node.scene_file_path,
		"groups": node.get_groups(),
		"exports": exports,
		"environment": describe_environment(node.environment) if node is WorldEnvironment and node.environment != null else null,
		"speaker": describe_speaker(node),
		"label3d": describe_label3d(node),
		"control_layout": describe_control_layout(node),
		"light": describe_light(node),
		"particles": describe_particles(node),
		"render_surfaces": describe_render_surfaces(node),
        "physics": {"layer": node.collision_layer, "mask": node.collision_mask, "disabled": false} if node is CollisionObject3D else ({"layer": 1,"mask": 1,"disabled": node.disabled} if node is CollisionShape3D else null),
	})
	for description in node.get_signal_list():
		for entry in node.get_signal_connection_list(description.name):
			if not entry.flags & Object.CONNECT_PERSIST:
				continue
			var handler: Callable = entry.callable
			var target := handler.get_object() as Node
			var in_scene := target != null and (root == target or root.is_ancestor_of(target))
			connections.append({
				"source": path,
				"target": str(root.get_path_to(target)) if in_scene else null,
				"signal": description.name,
				"arguments": description.args.size(),
				"method": handler.get_method(),
				"valid": handler.is_valid(),
				"flags": entry.flags,
				"binds": describe_value(handler.get_bound_arguments(), root),
				"unbinds": handler.get_unbound_arguments_count(),
			})
	if node is AnimationPlayer:
		var player := node as AnimationPlayer
		var target_root := player.get_node_or_null(player.root_node)
		for clip_name in player.get_animation_list():
			animations.append({
				"player": path,
				"name": clip_name,
				"autoplay": player.autoplay == clip_name,
				"speed_scale": player.speed_scale,
				"method_call_mode": player.callback_mode_method,
				"target_root": str(root.get_path_to(target_root)) if target_root != null else null,
				"data": describe_animation(player.get_animation(clip_name), root, target_root),
			})
	for child in node.get_children():
		collect_tree(root, child, nodes, animations, connections)


func describe_control_layout(node: Node) -> Variant:
	if not node is Control: return null
	var minimums = {}
	var previous_locale = TranslationServer.get_locale()
	var original_text = node.text if node is Label or node is Button else ""
	for language in ["EN", "RU", "BR", "DE", "EE", "ES LATAM", "ES", "FR", "IT", "JA", "KO", "PL", "PT", "TR", "UA", "ZHS", "ZHT"]:
		var godot_locale = language # Source catalogs intentionally use uppercase identifiers.
		TranslationServer.set_locale(godot_locale)
		if node is Label or node is Button: node.text = TranslationServer.translate(original_text)
		var minimum = node.get_combined_minimum_size()
		if node is Label and node.autowrap_mode == TextServer.AUTOWRAP_OFF and not node.clip_text:
			var font: Font = node.get_theme_font("font")
			var shaped = font.get_multiline_string_size(node.text, HORIZONTAL_ALIGNMENT_LEFT, -1, node.get_theme_font_size("font_size"))
			minimum = minimum.max(shaped)
		minimums[language] = [minimum.x, minimum.y]
	if node is Label or node is Button: node.text = original_text
	TranslationServer.set_locale(previous_locale)
	return {"anchors":[node.anchor_left,node.anchor_top,node.anchor_right,node.anchor_bottom],
		"offsets":[node.offset_left,node.offset_top,node.offset_right,node.offset_bottom],
		"grow":[node.grow_horizontal,node.grow_vertical], "minimums":minimums}


func describe_light(node: Node) -> Variant:
	if not (node is OmniLight3D or node is DirectionalLight3D): return null
	var directional := node is DirectionalLight3D
	return {"color": [node.light_color.r, node.light_color.g, node.light_color.b],
		"energy": node.light_energy, "range": 0.0 if directional else node.omni_range, "attenuation": 1.0 if directional else node.omni_attenuation,
		"cull_mask": node.light_cull_mask, "negative": node.light_negative, "shadow": node.shadow_enabled}


func describe_label3d(node: Node) -> Variant:
	if not node is Label3D:
		return null
	var font: Font = node.font
	while font is FontVariation:
		font = font.base_font
	return {"text": node.text, "font_path": font.resource_path if font != null else "",
		"font_size": node.font_size, "pixel_size": node.pixel_size,
		"horizontal_alignment": node.horizontal_alignment, "vertical_alignment": node.vertical_alignment,
		"line_spacing": node.line_spacing, "modulate": [node.modulate.r, node.modulate.g, node.modulate.b, node.modulate.a],
		"shaded": node.shaded, "no_depth_test": node.no_depth_test, "transparency": node.transparency}


func describe_environment(env: Environment) -> Dictionary:
	var panorama := ""
	if env.sky != null and env.sky.sky_material is ShaderMaterial:
		var sky_material: ShaderMaterial = env.sky.sky_material
		if sky_material.shader != null and sky_material.shader.resource_path == "res://multiplayer/misc/mp_shader_sky.gdshader":
			panorama = "@source_mp_sky"
	if env.sky != null and env.sky.sky_material is PanoramaSkyMaterial:
		var material: PanoramaSkyMaterial = env.sky.sky_material
		if material.panorama != null: panorama = material.panorama.resource_path
	return {
		"sky_panorama": panorama, "sky_energy": env.background_energy_multiplier,
		"sky_rotation": [env.sky_rotation.x, env.sky_rotation.y, env.sky_rotation.z],
		"enabled": env.adjustment_enabled, "brightness": env.adjustment_brightness,
		"contrast": env.adjustment_contrast, "saturation": env.adjustment_saturation,
		"background_mode": env.background_mode, "background": describe_value(env.background_color),
		"ambient_color": [env.ambient_light_color.r, env.ambient_light_color.g, env.ambient_light_color.b],
		"fog_enabled": env.fog_enabled, "fog_density": env.fog_density,
        "fog_color": [env.fog_light_color.r, env.fog_light_color.g, env.fog_light_color.b],
        "fog_energy": env.fog_light_energy, "fog_height": env.fog_height, "fog_height_density": env.fog_height_density,
        "ambient_energy": env.ambient_light_energy, "exposure": env.tonemap_exposure, "tonemap_mode": env.tonemap_mode,
	}


func collect_scene_states(packed: PackedScene, output: Array[Dictionary], seen: Dictionary) -> void:
	if seen.has(packed):
		return
	seen[packed] = true
	var state := packed.get_state()
	var connections: Array[Dictionary] = []
	var children: Array[PackedScene] = []
	for i in state.get_connection_count():
		connections.append({
			"source": str(state.get_connection_source(i)),
			"target": str(state.get_connection_target(i)),
			"signal": state.get_connection_signal(i),
			"method": state.get_connection_method(i),
			"flags": state.get_connection_flags(i),
			"binds": describe_value(state.get_connection_binds(i)),
			"unbinds": state.get_connection_unbinds(i),
		})
	for i in state.get_node_count():
		var instance := state.get_node_instance(i)
		if instance != null:
			children.append(instance)
	output.append({"scene": packed.resource_path, "connections": connections})
	for child in children:
		collect_scene_states(child, output, seen)


func describe_animation(clip: Animation, root: Node, target_root: Node) -> Dictionary:
	var tracks: Array[Dictionary] = []
	for index in clip.get_track_count():
		var type := clip.track_get_type(index)
		var path := clip.track_get_path(index)
		var names := NodePath(str(path.get_concatenated_names()))
		var target: Node = null
		if target_root != null:
			target = target_root if names.is_empty() else target_root.get_node_or_null(names)
		var keys: Array[Dictionary] = []
		for key in clip.track_get_key_count(index):
			keys.append({
				"time": clip.track_get_key_time(index, key),
				"transition": clip.track_get_key_transition(index, key),
				"value": describe_value(clip.track_get_key_value(index, key), root),
			})
		tracks.append({
			"path": str(path),
			"target": str(root.get_path_to(target)) if target != null else null,
			"property": str(path.get_concatenated_subnames()),
			"type": type,
			"enabled": clip.track_is_enabled(index),
			"interpolation": clip.track_get_interpolation_type(index),
			"loop_wrap": clip.track_get_interpolation_loop_wrap(index),
			"update_mode": clip.value_track_get_update_mode(index) if type == Animation.TYPE_VALUE else null,
			"keys": keys,
		})
	return {"length": clip.length, "loop_mode": clip.loop_mode, "tracks": tracks}


func describe_value(value: Variant, root: Node = null, depth: int = 0) -> Variant:
	if value == null:
		return null
	if depth >= 64:
		return {"type": "unsupported_depth"}
	match typeof(value):
		TYPE_NIL, TYPE_BOOL, TYPE_INT, TYPE_FLOAT, TYPE_STRING:
			return value
		TYPE_STRING_NAME:
			return str(value)
		TYPE_VECTOR2:
			return {"type": "Vector2", "components": [value.x, value.y]}
		TYPE_VECTOR3:
			return {"type": "Vector3", "components": [value.x, value.y, value.z]}
		TYPE_QUATERNION:
			return {"type": "Quaternion", "components": [value.x, value.y, value.z, value.w]}
		TYPE_COLOR:
			return {"type": "Color", "components": [value.r, value.g, value.b, value.a]}
		TYPE_ARRAY:
			var items := []
			for entry in value:
				items.append(describe_value(entry, root, depth + 1))
			return {"type": "Array", "items": items}
		TYPE_DICTIONARY:
			var pairs := []
			for key in value:
				pairs.append([describe_value(key, root, depth + 1), describe_value(value[key], root, depth + 1)])
			return {"type": "Dictionary", "pairs": pairs}
		TYPE_OBJECT:
			if value is Environment:
				return {"type": "Environment", "resource": value.resource_path, "environment": describe_environment(value)}
			if value is Resource:
				var rec := {"type": value.get_class(), "resource": value.resource_path}
				var rscript: Script = value.get_script()
				if rscript != null and not rscript.resource_path.is_empty():
					var rexports := {}
					for prop in rscript.get_script_property_list():
						if prop.usage & PROPERTY_USAGE_EDITOR and prop.usage & PROPERTY_USAGE_STORAGE:
							rexports[prop.name] = describe_value(value.get(prop.name), root, depth + 1)
					rec["script"] = rscript.resource_path
					rec["exports"] = rexports
				return rec
			if value is Node and root != null and (value == root or root.is_ancestor_of(value)):
				return {"type": "Node", "path": str(root.get_path_to(value))}
			return {"type": "unsupported_object"}
		_:
			return {"type": type_string(typeof(value)), "godot": var_to_str(value)}

func describe_particles(node: Node) -> Variant:
	if not node is GPUParticles3D or not node.process_material is ParticleProcessMaterial: return null
	var p: ParticleProcessMaterial = node.process_material
	var mesh: Mesh = node.draw_pass_1
	var mat: BaseMaterial3D = mesh.surface_get_material(0) if mesh != null and mesh.get_surface_count() else null
	var curve := []
	if p.scale_curve != null and p.scale_curve.curve != null:
		for i in 257: curve.append(p.scale_curve.curve.sample_baked(float(i)/256.0))
	return {"amount":node.amount,"lifetime":node.lifetime,"one_shot":node.one_shot,"local_coords":node.local_coords,
		"emitting":node.emitting,"explosiveness":node.explosiveness,"randomness":node.randomness,
		"emission_shape":int(p.emission_shape),
		"emission_box_extents":[p.emission_box_extents.x,p.emission_box_extents.y,p.emission_box_extents.z],
		"emission_sphere_radius":p.emission_sphere_radius,
		"initial_velocity_min":p.initial_velocity_min,"initial_velocity_max":p.initial_velocity_max,
		"direction":[p.direction.x,p.direction.y,p.direction.z],"spread":p.spread,"flatness":p.flatness,
		"gravity":[p.gravity.x,p.gravity.y,p.gravity.z],"scale_min":p.scale_min,"scale_max":p.scale_max,"scale_curve":curve,
		"color":[p.color.r,p.color.g,p.color.b,p.color.a],"turbulence_enabled":p.turbulence_enabled,
		"turbulence_noise_strength":p.turbulence_noise_strength,
		"texture":mat.albedo_texture.resource_path if mat != null and mat.albedo_texture != null else "",
		"albedo":[mat.albedo_color.r,mat.albedo_color.g,mat.albedo_color.b,mat.albedo_color.a] if mat != null else [1,1,1,1],
		"shading_mode":mat.shading_mode if mat != null else 1,
		"quad_size":[mesh.size.x,mesh.size.y] if mesh is QuadMesh else ([mesh.radius * 2.0, mesh.height] if mesh is SphereMesh else [1,1])}

func describe_render_surfaces(node: Node) -> Variant:
	if not node is MeshInstance3D or node.mesh == null: return null
	var result := []
	for i in node.mesh.get_surface_count():
		var material=node.get_active_material(i)
		result.append({"surface":i,"cull_mode":material.cull_mode if material is BaseMaterial3D else 0,
			"shading_mode":material.shading_mode if material is BaseMaterial3D else 1,"transparency":node.transparency, "texture_filter":material.texture_filter if material is BaseMaterial3D else 3,
			"material_transparency":material.transparency if material is BaseMaterial3D else -1})
	return result
