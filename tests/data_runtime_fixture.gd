class_name DataRuntimeFixture extends Node

var filter

func json_echo() -> String:
    var parsed: Dictionary = JSON.parse_string("{\"ok\":true,\"rows\":[4, null, \"ok\"]}")
    return JSON.stringify(parsed)

func mix_control() -> float:
    var bus: int = AudioServer.get_bus_index("Aux")
    AudioServer.set_bus_volume_db(bus, -6.0)
    AudioServer.set_bus_mute(bus, true)
    if not AudioServer.is_bus_mute(bus):
        return 1.0
    return AudioServer.get_bus_volume_db(bus)

func read_label(path: String) -> String:
    var handle: FileAccess = FileAccess.open(path, FileAccess.READ)
    if handle == null:
        return "unavailable"
    var packet: Dictionary = handle.get_var()
    return packet["label"]

func project_name() -> String:
    return ProjectSettings.get_setting("application/config/name", "fallback")

func audio_property_count() -> int:
    var properties: Array = AudioServer.get_property_list()
    return properties.size()

func set_cutoff(frequency: float) -> float:
    filter = AudioServer.get_bus_effect(AudioServer.get_bus_index("Aux"), 0)
    if filter == null:
        return -1.0
    filter.cutoff_hz = frequency
    return filter.cutoff_hz
