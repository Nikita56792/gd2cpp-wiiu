class_name LegacySignalFixture extends Node

signal step
var source: LegacySignalFixture
var observed: int = 0

func run():
    await source.step
    observed += 1
    await step
    observed += 1
