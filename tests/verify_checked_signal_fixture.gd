extends SceneTree

func _initialize() -> void:
    run_probe.call_deferred()

func expect(actual: int, expected: int) -> bool:
    if actual != expected:
        push_error("Expected %d, received %d" % [expected, actual])
        quit(1)
        return false
    return true

func run_probe() -> void:
    var fixture = load("res://checked_signal_fixture.tscn").instantiate()
    root.add_child(fixture)
    fixture.begin()
    if not expect(fixture.observed, 0):
        return
    fixture.step.emit(7)
    if not expect(fixture.observed, 8):
        return
    fixture.step.emit(11)
    if not expect(fixture.deferred_observed, 0):
        return
    await process_frame
    if not expect(fixture.deferred_observed, 15):
        return
    print("GODOT_SCENE_SIGNAL deferred trace 0,15 PASS")
    await create_timer(0.15).timeout
    if not expect(fixture.observed, 10):
        return
    fixture.step.emit(7)
    if not expect(fixture.observed, 10):
        return
    print("GODOT_SCENE_SIGNAL state trace 0,8,10,10 PASS")
    fixture.collect_values()
    if not expect(fixture.capture_stage, 0):
        return
    fixture.sampled.emit(42)
    if not expect(fixture.capture_stage, 1):
        return
    fixture.sampled.emit(99)
    if not expect(fixture.capture_stage, 2):
        return
    await process_frame
    if not expect(fixture.capture_stage, 3):
        return
    print("GODOT_SCENE_SIGNAL value trace 0,1,2,3 PASS")
    fixture.collect_pair()
    fixture.pair_ready.emit(17, "pair")
    if not expect(fixture.capture_stage, 4):
        return
    print("GODOT_SCENE_SIGNAL signal arguments PASS")
    paused = true
    fixture.wait_pause_sensitive()
    fixture.wait_always()
    await process_frame
    if not expect(fixture.timer_stage, 2):
        return
    paused = false
    await process_frame
    if not expect(fixture.timer_stage, 3):
        return
    print("GODOT_SCENE_SIGNAL paused timer trace 0,2,3 PASS")
    fixture.queue_free()
    quit()
