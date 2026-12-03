extends SceneTree
# Preserve Godot's imported BC blocks, original dimensions and authored mipmaps.
func _initialize():
	var args = OS.get_cmdline_user_args()
	var manifest = JSON.parse_string(FileAccess.get_file_as_string(args[0]))
	var output = args[1]
	DirAccess.make_dir_recursive_absolute(output)
	var written = {}
	var records = []
	for record in manifest.records:
		var name = record.output.get_file().get_basename()
		if written.has(name): continue
		var texture = load("res://" + record.source) as Texture2D
		if texture == null: push_error("Cannot load " + record.source); quit(1); return
		var image = texture.get_image()
		if image == null: push_error("No pixels " + record.source); quit(1); return
		var format = 0
		match image.get_format():
			Image.FORMAT_DXT1: format = 1
			Image.FORMAT_DXT3: format = 2
			Image.FORMAT_DXT5: format = 3
			_:
				if image.is_compressed():
					if image.decompress() != OK: push_error("Cannot decompress " + record.source); quit(1); return
				image.convert(Image.FORMAT_RGBA8)
		var data = image.get_data()
		var file = FileAccess.open(output.path_join(name + ".gxt"), FileAccess.WRITE)
		file.big_endian = true
		file.store_buffer("GXT1".to_ascii_buffer())
		for v in [1, format, image.get_width(), image.get_height(), image.get_mipmap_count()+1, data.size(), int(image.detect_alpha() != Image.ALPHA_NONE)]: file.store_32(v)
		file.store_buffer(data)
		file.close()
		written[name] = true
		records.append({"file":name+".gxt", "source":record.source, "format":format, "width":image.get_width(), "height":image.get_height(), "mipmaps":image.get_mipmap_count()+1, "bytes":data.size(), "sha256":sha256(data)})
	var report = FileAccess.open(args[2], FileAccess.WRITE)
	report.store_string(JSON.stringify(records,"\t"))
	print("PASS: native Godot texture payloads: ", records.size())
	quit()

func sha256(data: PackedByteArray) -> String:
	var context = HashingContext.new()
	context.start(HashingContext.HASH_SHA256)
	context.update(data)
	return context.finish().hex_encode()
