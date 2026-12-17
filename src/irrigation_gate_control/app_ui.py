from pathlib import Path

from pydoover import ui

from .app_tags import IrrigationGateControlTags


# Tag-backed resolvers for fields that change at runtime. The UI schema is
# published once at setup, so we bind these to tags and update the tags each
# cycle (see application.py) rather than mutating the elements directly.
_APP_DISPLAY_NAME = '$tag.app().app_display_name:string:"Irrigation Gate Control"'
_HIDE_OPEN = "$tag.app().hide_open_button:boolean:false"
_HIDE_CLOSE = "$tag.app().hide_close_button:boolean:false"
_HIDE_CANCEL = "$tag.app().hide_cancel_button:boolean:true"
_HIDE_TIME = "$tag.app().hide_time_remaining:boolean:true"


class SecondsTimestamp(ui.Timestamp):
    """Timestamp that counts down in seconds ("in 1m 23s") rather than the
    default minute precision ("in a few seconds"). pydoover's Timestamp
    doesn't expose these fields yet, so add them to the schema here."""

    def to_dict(self):
        result = super().to_dict()
        result["precision"] = "second"
        result["absoluteFormat"] = "HH:mm:ss"
        return result


class IrrigationGateControlUI(ui.UI, display_name=_APP_DISPLAY_NAME):
    # Estimated position (no sensor) — integrated from movement time vs the
    # configured open/close durations. Always visible.
    percent_open = ui.NumericVariable(
        "Gate % Open (ESTIMATED)",
        value=IrrigationGateControlTags.percent_open,
        units="%",
        precision=0,
        form=ui.Widget.radial,
        # Ranges define the gauge's 0-100 arc (closed -> open).
        ranges=[
            ui.Range("Closed", 0, 5, ui.Colour.grey),
            ui.Range(None, 5, 95, ui.Colour.blue),
            ui.Range("Open", 95, 100, ui.Colour.green),
        ],
        icon="dharmachakra",
        position=1,
    )
    # Above the buttons; only visible while the gate is actually moving.
    time_remaining = SecondsTimestamp(
        "Time Remaining",
        value=IrrigationGateControlTags.finishes_at,
        icon="clock",
        position=2,
        hidden=_HIDE_TIME,
    )
    # Move the gate to a set % then stop. Hidden while operating, like the
    # open/close buttons. Its value is coerced to the gate's estimated % open
    # each loop (application.py), so it always shows where the gate is.
    target_percent = ui.Slider(
        "Move To",
        name="target_percent",
        min_val=0,
        max_val=100,
        step_size=1,
        dual_slider=False,
        inverted=False,
        units="%",
        requires_confirm=True,
        icon="sliders",
        position=3,
        hidden=_HIDE_OPEN,
    )
    open_now = ui.Button(
        "Open Now",
        name="open_now",
        position=4,
        colour=ui.Colour.green,
        requires_confirm=True,
        hidden=_HIDE_OPEN,
    )
    close_now = ui.Button(
        "Close Now",
        name="close_now",
        position=5,
        colour=ui.Colour.green,
        requires_confirm=True,
        hidden=_HIDE_CLOSE,
    )
    # Shown only while the gate is being operated; lets the user abort.
    cancel = ui.Button(
        "Cancel",
        name="cancel",
        position=6,
        colour=ui.Colour.red,
        requires_confirm=False,
        hidden=_HIDE_CANCEL,
    )


def export():
    IrrigationGateControlUI(None, None, None).export(
        Path(__file__).parents[2] / "doover_config.json",
        "irrigation_gate_control",
    )
