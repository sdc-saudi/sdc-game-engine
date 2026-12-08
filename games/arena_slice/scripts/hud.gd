class_name ArenaHUD
extends CanvasLayer
## Minimal sci-fi HUD with score, cooldown bar, live `yaw`/`pitch`/`recoil`
## AnyMachine parameter sliders, renderer badge, and live piston stroke readout.

signal slider_param_changed(param_name: String, value: float)
signal fire_requested
signal camera_cycle_requested
signal reset_requested
signal patrol_toggled

var _syncing_sliders: bool = false

@onready var _score_label: Label = $MarginRoot/TopRow/StatsPanel/VBox/ScoreLabel
@onready var _hits_label: Label = $MarginRoot/TopRow/StatsPanel/VBox/HitsLabel
@onready var _renderer_label: Label = $MarginRoot/TopRow/InfoPanel/VBox/RendererLabel
@onready var _camera_label: Label = $MarginRoot/TopRow/InfoPanel/VBox/CameraLabel
@onready var _piston_label: Label = $MarginRoot/TopRow/InfoPanel/VBox/PistonLabel
@onready var _yaw_slider: HSlider = $MarginRoot/BottomRow/ControlPanel/VBox/YawRow/Slider
@onready var _yaw_val: Label = $MarginRoot/BottomRow/ControlPanel/VBox/YawRow/Value
@onready var _pitch_slider: HSlider = $MarginRoot/BottomRow/ControlPanel/VBox/PitchRow/Slider
@onready var _pitch_val: Label = $MarginRoot/BottomRow/ControlPanel/VBox/PitchRow/Value
@onready var _recoil_slider: HSlider = $MarginRoot/BottomRow/ControlPanel/VBox/RecoilRow/Slider
@onready var _recoil_val: Label = $MarginRoot/BottomRow/ControlPanel/VBox/RecoilRow/Value
@onready var _cooldown_bar: ProgressBar = $MarginRoot/BottomRow/ControlPanel/VBox/CooldownBar
@onready var _fire_btn: Button = $MarginRoot/BottomRow/ControlPanel/VBox/BtnRow/FireBtn
@onready var _cam_btn: Button = $MarginRoot/BottomRow/ControlPanel/VBox/BtnRow/CamBtn
@onready var _patrol_btn: Button = $MarginRoot/BottomRow/ControlPanel/VBox/BtnRow/PatrolBtn
@onready var _reset_btn: Button = $MarginRoot/BottomRow/ControlPanel/VBox/BtnRow/ResetBtn


func _ready() -> void:
	_yaw_slider.value_changed.connect(_on_yaw_changed)
	_pitch_slider.value_changed.connect(_on_pitch_changed)
	_recoil_slider.value_changed.connect(_on_recoil_changed)
	_fire_btn.pressed.connect(func() -> void: fire_requested.emit())
	_cam_btn.pressed.connect(func() -> void: camera_cycle_requested.emit())
	_patrol_btn.pressed.connect(func() -> void: patrol_toggled.emit())
	_reset_btn.pressed.connect(func() -> void: reset_requested.emit())

	var rmethod: String = RenderingServer.get_current_rendering_method()
	var rdriver: String = RenderingServer.get_current_rendering_driver_name()
	_renderer_label.text = "RENDERER: %s (%s)" % [rmethod.to_upper(), rdriver]


func update_stats(score: int, hits: int, shots: int, targets_cleared: int, total: int) -> void:
	_score_label.text = "SCORE  %04d" % score
	var acc: int = int(round((float(hits) / float(max(shots, 1))) * 100.0)) if shots > 0 else 0
	_hits_label.text = (
		"HITS %d/%d (%d%%)   TARGETS %d/%d"
		% [hits, shots, acc, targets_cleared, total]
	)


func update_params(yaw: float, pitch: float, recoil: float) -> void:
	_syncing_sliders = true
	_yaw_slider.value = yaw
	_pitch_slider.value = pitch
	_recoil_slider.value = recoil
	_yaw_val.text = "%.2f (%+.0f°)" % [yaw, (yaw - 0.5) * 120.0]
	_pitch_val.text = "%.2f (+%.0f°)" % [pitch, pitch * 60.0]
	_recoil_val.text = "%.2f (%.0fmm)" % [recoil, recoil * 140.0]
	_syncing_sliders = false


func update_telemetry(camera_name: String, stroke_mm: float, coax_mm: float, cd: float) -> void:
	_camera_label.text = "CAM [C]: " + camera_name
	_piston_label.text = "PISTONS: %.1f mm  (coax %.3f mm)" % [stroke_mm, coax_mm]
	_cooldown_bar.value = (1.0 - clampf(cd, 0.0, 1.0)) * 100.0


func set_patrol_label(active: bool) -> void:
	_patrol_btn.text = "STOP [P]" if active else "PATROL [P]"


func _on_yaw_changed(val: float) -> void:
	if not _syncing_sliders:
		slider_param_changed.emit("yaw", val)


func _on_pitch_changed(val: float) -> void:
	if not _syncing_sliders:
		slider_param_changed.emit("pitch", val)


func _on_recoil_changed(val: float) -> void:
	if not _syncing_sliders:
		slider_param_changed.emit("recoil", val)
