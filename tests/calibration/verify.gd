extends SceneTree

var exit_stage := -1

func _initialize() -> void:
    verify.call_deferred()

func expect(condition: bool, checkpoint: String) -> bool:
    if condition:
        print("GODOT_SCENE_FLOW ", checkpoint, " PASS")
        return true
    push_error("GODOT_SCENE_FLOW " + checkpoint + " failed")
    quit(1)
    return false

func verify() -> void:
    if change_scene_to_file("res://calibration.tscn") != OK:
        quit(1)
        return
    await scene_changed
    var source := current_scene
    var moving: Node3D = source.get_node("Moving")
    var timing: AnimationPlayer = source.get_node("Timing")
    if not expect(source.stage == 1, "source ready 1"):
        return
    if not expect(source.verify_range(), "range iteration"):
        return

    source.tree_exiting.connect(func(): exit_stage = source.stage)
    timing.advance(0.5)
    if not expect(source.stage == 1 and is_equal_approx(moving.position.x, 2.0), "halfway 1 x2"):
        return
    await process_frame
    await process_frame
    if not expect(source.stage == 10, "deferred chain 10"):
        return

    timing.advance(0.5)
    if not expect(source.stage == 20 and is_equal_approx(moving.position.x, 4.0), "finished 20 x4"):
        return
    await scene_changed
    if not expect(exit_stage == 120 and current_scene.name == "Report"
            and current_scene.stage == 7, "changed scene 120 7"):
        return
    await process_frame
    if not expect(current_scene.stage == 8, "destination 8"):
        return
    quit()
