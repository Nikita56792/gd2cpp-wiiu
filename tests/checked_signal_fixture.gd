class_name CheckedSignalFixture extends Node

signal step(code: int)
signal idle_completed(code: int)
signal sampled(value: int)
signal pair_ready(score: int, caption: String)
var capture_stage: int = 0
var timer_stage: int = 0
var deferred_observed: int = 0
var observed: int = 0

func begin():
    await step
    observed += 1
    await get_tree().create_timer(0.1).timeout
    observed += 2

func on_step(code: int, label: String):
    if label == "fixture":
        observed += code

func on_idle(code: int, label: String):
    if label == "idle":
        deferred_observed += code
        idle_completed.emit(code + 1)

func on_idle_completed(code: int):
    deferred_observed += code

func sample_text() -> String:
    var value: int = await sampled
    if value == 42:
        return "sampled value with an allocated string"
    return "unexpected"

func sample_false() -> bool:
    await sampled
    return false

func forward_sample() -> String:
    return await sample_text()

func collect_values():
    var sample: String = ""
    sample = await forward_sample()
    if sample == "sampled value with an allocated string":
        capture_stage = 1
    var answered: bool = await sample_false()
    if not answered:
        capture_stage = 2
    await get_tree().process_frame
    capture_stage = 3

func collect_pair():
    var received: Array = await pair_ready
    if received.size() == 2 and received[0] == 17 and received[1] == "pair":
        capture_stage = 4

func wait_pause_sensitive():
    await get_tree().create_timer(0.0, false).timeout
    timer_stage += 1

func wait_always():
    await get_tree().create_timer(0.0, true, false, true).timeout
    timer_stage += 2
