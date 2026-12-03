extends SceneTree

func _initialize():
	var folder = OS.get_cmdline_user_args()[0]
	var root = Node3D.new()
	root.name = "Probe"
	var target = Node3D.new()
	target.name = "target"
	root.add_child(target)
	target.owner = root
	var player = AnimationPlayer.new()
	player.name = "AnimationPlayer"
	root.add_child(player)
	player.owner = root
	var library = AnimationLibrary.new()
	for mode in ["cubic", "wrap", "bezier"]:
		var clip = Animation.new()
		clip.length = 2.3
		clip.loop_mode = Animation.LOOP_LINEAR if mode == "wrap" else Animation.LOOP_NONE
		var index = clip.add_track(Animation.TYPE_BEZIER if mode == "bezier" else Animation.TYPE_VALUE)
		clip.track_set_path(index, NodePath("target:rotation:y" if mode == "bezier" else "target:position"))
		clip.track_set_interpolation_type(index, Animation.INTERPOLATION_CUBIC)
		if mode == "bezier":
			clip.bezier_track_insert_key(index, 0.2, 0.4, Vector2(-0.1, -0.2), Vector2(0.5, 0.7))
			clip.bezier_track_insert_key(index, 1.7, 1.2, Vector2(-0.8, 0.3), Vector2(0.1, 0.2))
		else:
			for key in [[0.2, Vector3(2, 0, 0)], [0.9, Vector3(-3, 0, 0)], [1.7, Vector3(5, 0, 0)]]:
				clip.track_insert_key(index, key[0], key[1])
		library.add_animation(mode, clip)
	player.add_animation_library("", library)
	var packed = PackedScene.new()
	packed.pack(root)
	ResourceSaver.save(packed, folder.path_join("curves.tscn"))
	var samples = FileAccess.open(folder.path_join("samples.tsv"), FileAccess.WRITE)
	for mode in ["cubic", "wrap", "bezier"]:
		var clip = library.get_animation(mode)
		for step in range(231):
			var time = step * 0.01
			var value = clip.bezier_track_interpolate(0, time) if mode == "bezier" else clip.value_track_interpolate(0, time).x
			samples.store_line("%s %.9f %.9f" % [mode, time, value])
	samples.close()
	root.free()
	quit()
