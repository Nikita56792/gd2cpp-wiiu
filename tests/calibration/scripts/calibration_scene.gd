class_name CalibrationScene extends Node3D

signal sampled(amount: int)
@export var animator: AnimationPlayer
var stage: int = 0
var range_argument_calls: int = 0

func range_argument(value: int) -> int:
    range_argument_calls = range_argument_calls * 10 + value
    return value

func verify_range() -> bool:
    var ascending: int = 0
    for sample in range(range_argument(1), range_argument(6), range_argument(2)):
        ascending = ascending * 10 + sample
    var descending: int = 0
    for sample in range(5, 0, -2):
        descending = descending * 10 + sample
    var empty: int = 0
    for sample in range(1, 5, -1):
        empty += 1
    for sample in range(5, 1):
        empty += 1
    var single_bound: int = 0
    for sample in range(3):
        single_bound += sample
    return ascending == 135 and descending == 531 and empty == 0 and single_bound == 3 and range_argument_calls == 162

func skip_condition() -> void:
    await ((get_tree().process_frame))

func _ready() -> void:
    if false: await(skip_condition())
    else: stage = 1
    if (false):
        await skip_condition()
    animator.play("calibrate")
    if stage == 1: await((animator.animation_finished))
    else: stage = -1
    stage += 10
    await(get_tree().create_timer(0.0, false).timeout)
    stage += 100
    get_tree().change_scene_to_file("res://report.tscn")

func take_measurement(amount: int, tag: String) -> void:
    if tag == "sample; calibration":
        stage += amount
        sampled.emit(amount)

func receive_sample(amount: int, multiplier: int) -> void:
    stage += amount * multiplier
