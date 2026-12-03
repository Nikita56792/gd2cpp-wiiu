extends SceneTree
## Export resolved skeleton binds and vertex influences through Godot, rather
## than decoding the private packed ArrayMesh skin representation.
var output_dir: String
var records: Array[Dictionary] = []
var attachments: Array[Dictionary] = []
var poses: Array[Dictionary] = []
var normal_records: Array[Dictionary] = []
var normal_dir: String
var normal_files := {}

func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() != 3:
		push_error("Expected source scene, output JSON and skin asset directory")
		quit(2)
		return
	output_dir = args[2]
	normal_dir = args[1].get_base_dir().path_join("normal_sources")
	DirAccess.make_dir_recursive_absolute(normal_dir)
	DirAccess.make_dir_recursive_absolute(output_dir)
	var packed := load(args[0]) as PackedScene
	if packed == null:
		quit(1)
		return
	var root := packed.instantiate()
	visit(root, root, args[0])
	root.free()
	var file := FileAccess.open(args[1], FileAccess.WRITE)
	if file == null:
		quit(1)
		return
	file.store_string(JSON.stringify({"skins": records, "bone_attachments": attachments, "bone_poses": poses, "source_normals": normal_records}, "\t"))
	file.close()
	print("[Skin export] ", records.size(), " surfaces, ", attachments.size(), " attachments, ", poses.size(), " bone poses")
	quit()

func transform_values(value: Transform3D) -> Array:
	# Match Transform3D's textual row order, consumed by layout_loader.cpp.
	return [value.basis.x.x, value.basis.y.x, value.basis.z.x,
		value.basis.x.y, value.basis.y.y, value.basis.z.y,
		value.basis.x.z, value.basis.y.z, value.basis.z.z,
		value.origin.x, value.origin.y, value.origin.z]

func visit(root: Node, node: Node, scene: String) -> void:
	if node is Skeleton3D:
		for index in node.get_bone_count():
			poses.append({"skeleton": str(root.get_path_to(node)), "bone": node.get_bone_name(index),
				"transform": transform_values(node.get_bone_pose(index))})
	if node is BoneAttachment3D:
		var skeleton := node.get_parent() as Skeleton3D
		if skeleton != null:
			attachments.append({"path": str(root.get_path_to(node)), "skeleton": str(root.get_path_to(skeleton)), "bone": str(node.bone_name)})
	if node is MeshInstance3D and node.mesh != null:
		if node.mesh is ArrayMesh:
			for surface in node.mesh.get_surface_count(): export_normals(root, node, surface, scene)
		var skeleton := node.get_node_or_null(node.skeleton) as Skeleton3D
		# The shipped dealer-head mesh already contains its final static shape;
		# its stale Skin bind offsets stretch it, while all head-look clips rotate
		# the MeshInstance itself. Preserve that accepted geometry. Animated smoker
		# skeletons still use their exported vertex weights and bone poses.
		if skeleton != null and not str(root.get_path_to(node)).begins_with("dealer model parent/dealer head rigged1/"):
			for surface in node.mesh.get_surface_count():
				export_surface(root, node, skeleton, surface, scene)
	for child in node.get_children():
		visit(root, child, scene)

func export_surface(root: Node, node: MeshInstance3D, skeleton: Skeleton3D, surface: int, scene: String) -> void:
	var arrays: Array = node.mesh.surface_get_arrays(surface)
	if arrays.is_empty() or arrays[Mesh.ARRAY_BONES] == null or arrays[Mesh.ARRAY_BONES].is_empty():
		return
	var vertices: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
	var normals: PackedVector3Array = arrays[Mesh.ARRAY_NORMAL] if arrays[Mesh.ARRAY_NORMAL] != null else PackedVector3Array()
	var uvs: PackedVector2Array = arrays[Mesh.ARRAY_TEX_UV] if arrays[Mesh.ARRAY_TEX_UV] != null else PackedVector2Array()
	var bones: PackedInt32Array = arrays[Mesh.ARRAY_BONES]
	var weights: PackedFloat32Array = arrays[Mesh.ARRAY_WEIGHTS]
	var influences := bones.size() / vertices.size()
	assert(influences == 4 or influences == 8)
	assert(weights.size() == bones.size())
	var owner := str(root.get_path_to(node))
	var filename := (scene + ":" + owner + ":" + str(surface)).sha256_text().substr(0, 24) + ".skin"
	var file := FileAccess.open(output_dir.path_join(filename), FileAccess.WRITE)
	assert(file != null)
	file.big_endian = true
	file.store_buffer("SKN1".to_ascii_buffer())
	file.store_32(vertices.size())
	file.store_32(influences)
	for index in vertices.size():
		var n := normals[index] if normals.size() == vertices.size() else Vector3(0, 0, 1)
		var uv := uvs[index] if uvs.size() == vertices.size() else Vector2.ZERO
		for component in [vertices[index].x, vertices[index].y, vertices[index].z, n.x, n.y, n.z, uv.x, uv.y]:
			file.store_float(component)
		for influence in influences:
			var offset := index * influences + influence
			file.store_16(bones[offset])
			file.store_float(weights[offset])
	file.close()
	var binds: Array[Dictionary] = []
	if node.skin != null:
		for index in node.skin.get_bind_count():
			var bone := node.skin.get_bind_bone(index)
			var bone_name := str(node.skin.get_bind_name(index))
			if bone_name.is_empty(): bone_name = skeleton.get_bone_name(bone)
			binds.append({"bone": bone_name, "transform": transform_values(node.skin.get_bind_pose(index))})
	else:
		for index in skeleton.get_bone_count():
			binds.append({"bone": skeleton.get_bone_name(index), "transform": transform_values(skeleton.get_bone_global_rest(index).affine_inverse())})
	var reference_samples: Array[Dictionary] = []
	for index in [0, vertices.size()/2, vertices.size()-1]:
		var result := Vector3.ZERO
		for influence in influences:
			var offset: int = index*influences+influence
			var bind_index: int = bones[offset]
			var bone_index: int = skeleton.find_bone(binds[bind_index].bone)
			var bind_pose: Transform3D = node.skin.get_bind_pose(bind_index) if node.skin != null else skeleton.get_bone_global_rest(bone_index).affine_inverse()
			result += (skeleton.get_bone_global_pose(bone_index)*bind_pose*vertices[index])*weights[offset]
		reference_samples.append({"index":index,"position":[result.x,result.y,result.z]})
	records.append({"owner": owner, "surface": surface, "file": filename,
		"skeleton": str(root.get_path_to(skeleton)), "binds": binds, "vertices": vertices.size(), "reference_samples":reference_samples})

func export_normals(root: Node, node: MeshInstance3D, surface: int, scene: String) -> void:
	var arrays := node.mesh.surface_get_arrays(surface)
	if arrays.is_empty() or arrays[Mesh.ARRAY_NORMAL] == null: return
	var normals: PackedVector3Array = arrays[Mesh.ARRAY_NORMAL]
	if normals.is_empty(): return
	var key: String = node.mesh.resource_path + ":" + str(surface)
	if node.mesh.resource_path.is_empty(): key = scene + ":" + str(root.get_path_to(node)) + ":" + str(surface)
	var filename: String = normal_dir.path_join(key.sha256_text().substr(0,24)+".normals")
	if not normal_files.has(filename):
		var file := FileAccess.open(filename, FileAccess.WRITE)
		assert(file != null)
		file.big_endian = true
		file.store_32(normals.size())
		for normal in normals:
			file.store_float(normal.x)
			file.store_float(normal.y)
			file.store_float(normal.z)
		file.close()
		normal_files[filename] = true
	var record := {"owner": str(root.get_path_to(node)), "surface": surface, "file": filename}
	if arrays[Mesh.ARRAY_TEX_UV] != null:
		var uvs: PackedVector2Array = arrays[Mesh.ARRAY_TEX_UV]
		if uvs.size() == normals.size():
			var uv_file := filename + ".uvs"
			var file := FileAccess.open(uv_file, FileAccess.WRITE)
			assert(file != null)
			file.big_endian = true
			for uv in uvs:
				file.store_float(uv.x)
				file.store_float(uv.y)
			file.close()
			record["uv_file"] = uv_file
	var vertices: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
	var positions_file := filename + ".positions"
	var positions_out := FileAccess.open(positions_file, FileAccess.WRITE)
	assert(positions_out != null)
	positions_out.big_endian = true
	for vertex in vertices:
		positions_out.store_float(vertex.x)
		positions_out.store_float(vertex.y)
		positions_out.store_float(vertex.z)
	positions_out.close()
	record["positions_file"] = positions_file
	if arrays[Mesh.ARRAY_INDEX] != null:
		var indices: PackedInt32Array = arrays[Mesh.ARRAY_INDEX]
		if not indices.is_empty():
			var indices_file := filename + ".indices"
			var indices_out := FileAccess.open(indices_file, FileAccess.WRITE)
			assert(indices_out != null)
			indices_out.big_endian = true
			for idx in indices:
				indices_out.store_16(idx)
			indices_out.close()
			record["indices_file"] = indices_file
	normal_records.append(record)
