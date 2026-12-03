extends SceneTree

func fixture() -> Dictionary:
    return {
        "label": "Привет 🌟",
        "large": 9007199254740993,
        "entries": [false, null, -8, 1.0625, Vector2(2.0, 3.0)],
    }

func _initialize() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size() != 2:
        quit(2)
        return
    var packet := fixture()
    if args[0] == "write":
        var file := FileAccess.open(args[1], FileAccess.WRITE)
        if file == null or not file.store_var(packet):
            quit(1)
            return
        file.close()
    elif args[0] == "read":
        var file := FileAccess.open(args[1], FileAccess.READ)
        if file == null or file.get_var() != packet:
            quit(1)
            return
        file.close()
    else:
        quit(2)
        return
    print("GODOT_DATA_COMPAT binary packet PASS")
    var aux := AudioServer.get_bus_index("Aux")
    if aux < 1:
        quit(1)
        return
    var fixture_script = load("res://data_runtime_fixture.gd").new()
    var gain_ok: bool = fixture_script.mix_control() == -6.0 and AudioServer.is_bus_mute(aux)
    var metadata_ok: bool = fixture_script.project_name() == "Wii U signal fixture" and \
        fixture_script.audio_property_count() == AudioServer.get_property_list().size()
    var filter_ok: bool = fixture_script.set_cutoff(760.0) == 760.0
    fixture_script.free()
    if not gain_ok or not metadata_ok or not filter_ok:
        quit(1)
        return
    print("GODOT_DATA_COMPAT AudioServer controls PASS")
    quit()

