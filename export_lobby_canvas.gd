extends SceneTree

func _initialize():
	call_deferred("export_effects")

func export_effects():
	var args = OS.get_cmdline_user_args()
	var output = args[0]
	var root = load("res://multiplayer/scenes/mp_lobby.tscn").instantiate()
	var records = []
	for path in ["ui/vhs bleed/rect vhs bleed", "ui/vhs grain/rect vhs grain"]:
		var mat: ShaderMaterial = root.get_node(path).material
		var parameters = {}
		for uniform in mat.shader.get_shader_uniform_list():
			var value = mat.get_shader_parameter(uniform.name)
			if value is Texture2D:
				var image = value.get_image()
				if image == null:
					await value.changed
					image = value.get_image()
				var file = output.get_base_dir().path_join("lobby-noise.png")
				image.save_png(file)
				parameters[uniform.name] = {"texture": file}
			elif value is Vector2:
				parameters[uniform.name] = [value.x, value.y]
			elif value is float or value is int or value is bool:
				parameters[uniform.name] = value
		records.append({"path": path, "shader": mat.shader.resource_path,
			"code": mat.shader.code, "parameters": parameters})
	var file = FileAccess.open(output, FileAccess.WRITE)
	file.store_string(JSON.stringify(records, "\t"))
	root.free()
	quit()
