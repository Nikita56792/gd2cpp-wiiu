class_name CalibrationReport extends Node

var stage: int = 0

func _ready() -> void:
    stage = 7
    await ((get_tree().process_frame))
    stage = 8
