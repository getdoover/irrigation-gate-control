from pydoover.tags import Tag, Tags


class IrrigationGateControlTags(Tags):
    gate_state = Tag("string", default="off")

    # App tile heading — updated each loop to show the current state.
    app_display_name = Tag("string", default="Irrigation Gate Control")
    # When the current open/close movement will finish, in ms since epoch
    # (None when idle). Shown as a live countdown in the UI.
    finishes_at = Tag("number", default=None)
    # Estimated gate position 0-100% (no sensor; integrated from movement time).
    # Persisted so the estimate survives restarts.
    percent_open = Tag("number", default=0)

    # UI element visibility. The UI schema is published once at setup, so we
    # can't mutate element.hidden from main_loop — it's bound to these tags in
    # app_ui.py and toggled here each cycle; the platform re-resolves on render.
    hide_open_button = Tag("boolean", default=False)
    hide_close_button = Tag("boolean", default=False)
    hide_cancel_button = Tag("boolean", default=True)
    hide_time_remaining = Tag("boolean", default=True)
