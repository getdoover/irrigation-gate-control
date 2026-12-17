import logging
import time

from pydoover import ui
from pydoover.docker import Application

from .app_config import IrrigationGateControlConfig
from .app_state import IrrigationGateControlState
from .app_tags import IrrigationGateControlTags
from .app_ui import IrrigationGateControlUI

log = logging.getLogger()


def get_remote_key(remote):
    return remote.lower().replace(" ", "_")


# Human-readable label for each state, shown in the app display string.
STATE_LABELS = {
    "off": "Idle",
    "prep_opening": "Preparing to open",
    "opening": "Opening",
    "prep_closing": "Preparing to close",
    "closing": "Closing",
    "finished_movement": "Movement complete",
    "error": "Error",
}
# States where the gate is being operated: open/close buttons hidden, cancel shown.
OPERATING_STATES = {"prep_opening", "opening", "prep_closing", "closing"}
# States where the gate is actively moving on a timer (time remaining is shown).
MOVING_STATES = {"opening", "closing"}


def _clamp_percent(value: float) -> float:
    return max(0.0, min(100.0, value))


class IrrigationGateControlApplication(Application):
    config: IrrigationGateControlConfig  # not necessary, but helps your IDE provide autocomplete!
    tags: IrrigationGateControlTags
    ui: IrrigationGateControlUI

    config_cls = IrrigationGateControlConfig
    tags_cls = IrrigationGateControlTags
    ui_cls = IrrigationGateControlUI

    async def setup(self):
        self.state = IrrigationGateControlState(self)

        # Tracks the active timed movement so we can report time remaining and
        # integrate the estimated gate position.
        self._movement_phase = None
        self._movement_end = None
        self._move_start_time = None
        self._move_start_percent = 0.0

        # Target position (0-100) from the "Move To %" slider. While set, the
        # movement stops once the estimate reaches it instead of running the
        # full open/close time. None means a full open/close.
        self.target_percent = None

        # Seed the position estimate from the persisted tag so it survives
        # restarts; fall back to fully closed if we've never moved.
        seeded = self.tags.percent_open.value
        self.percent_open = float(seeded) if seeded is not None else 0.0

        self.open_direction = self.config.open_direction.value.lower()
        self.close_direction = (
            "reverse" if self.open_direction == "forward" else "forward"
        )

        self.controlled_remote_key = get_remote_key(self.config.controlled_remote.value)
        self.hydraulic_controller_name = self.config.hydraulic_controller.value

    async def main_loop(self):
        await self.process_state()

    async def process_state(self):
        s = await self.state.spin_state()
        log.info(f"State is: {s}")
        await self.tags.gate_state.set(s)

        self._track_movement(s)

        if self._target_reached(s):
            log.info(f"Target {self.target_percent}% reached, stopping gate")
            await self.state.finish_movement()
            s = await self.state.spin_state()
            await self.tags.gate_state.set(s)
            self._track_movement(s)

        if s not in OPERATING_STATES:
            self.target_percent = None

        if s in ("off", "finished_movement", "error"):
            await self.set_remote_request("off")

        elif s in ("prep_opening", "opening"):
            await self.set_remote_request(self.open_direction)

        elif s in ("prep_closing", "closing"):
            await self.set_remote_request(self.close_direction)

        await self.update_ui(s)

    def _track_movement(self, s: str):
        """Stamp the movement anchors on entry, clear them otherwise.

        The anchor (start time + position at start) lets us re-derive both the
        time remaining and the estimated position from scratch each loop,
        instead of accumulating per-loop float drift.
        """
        durations = {
            "opening": self.config.open_timeout.value,
            "closing": self.config.close_timeout.value,
        }
        if s in durations:
            # Only (re)stamp on entry so the countdown doesn't reset each loop.
            if self._movement_phase != s:
                self._movement_phase = s
                self._move_start_time = time.monotonic()
                self._move_start_percent = self.percent_open
                self._movement_end = self._move_start_time + self._movement_duration(
                    s, durations[s]
                )
        else:
            self._movement_phase = None
            self._movement_end = None

    def _movement_duration(self, s: str, full_travel: float) -> float:
        """Expected seconds for this movement: the full timeout, or the
        proportional part of it when heading for a slider target."""
        if self.target_percent is None or not full_travel:
            return full_travel
        distance = abs(self.target_percent - self._move_start_percent) / 100
        return min(full_travel, distance * full_travel)

    def _target_reached(self, s: str) -> bool:
        if self.target_percent is None or s not in MOVING_STATES:
            return False
        estimate = self._estimate_percent_open(s)
        if s == "opening":
            return estimate >= self.target_percent
        return estimate <= self.target_percent

    def _estimate_percent_open(self, s: str) -> float:
        """Re-derive the estimated position from elapsed movement time.

        Opening adds, closing subtracts, both in proportion to the configured
        full-travel time. Clamped to 0-100, which self-calibrates at the limits
        (a full open run hits 100, a full close run hits 0). Outside a movement
        the last estimate is held.
        """
        if s == "opening" and self._move_start_time is not None:
            travel = self.config.open_timeout.value or 0
            if travel <= 0:
                return 100.0
            elapsed = time.monotonic() - self._move_start_time
            return _clamp_percent(self._move_start_percent + elapsed / travel * 100)
        if s == "closing" and self._move_start_time is not None:
            travel = self.config.close_timeout.value or 0
            if travel <= 0:
                return 0.0
            elapsed = time.monotonic() - self._move_start_time
            return _clamp_percent(self._move_start_percent - elapsed / travel * 100)
        return self.percent_open

    async def update_ui(self, s: str):
        """Push state-dependent display string, visibility and time remaining."""
        label = STATE_LABELS.get(s, s)
        base = self.app_display_name or "Irrigation Gate"
        await self.tags.app_display_name.set(f"{base} - {label}")

        # Update the estimated position from the latest movement progress.
        self.percent_open = self._estimate_percent_open(s)
        await self.tags.percent_open.set(round(self.percent_open, 1))
        await self._coerce_slider()

        operating = s in OPERATING_STATES
        moving = s in MOVING_STATES

        await self.tags.hide_open_button.set(operating)
        await self.tags.hide_close_button.set(operating)
        await self.tags.hide_cancel_button.set(not operating)
        await self.tags.hide_time_remaining.set(not moving)

        if moving and self._movement_end is not None:
            # Convert the monotonic end time to wall-clock ms for the UI. Rounded
            # to the second so the tag doesn't change every loop from jitter.
            remaining = max(0.0, self._movement_end - time.monotonic())
            finishes_at = round(time.time() + remaining) * 1000
            if self.tags.finishes_at.value != finishes_at:
                await self.tags.finishes_at.set(finishes_at)
        else:
            await self.tags.finishes_at.set(None)

    async def _coerce_slider(self):
        """Keep the Move To slider showing the gate's estimated position.

        Written to the ui_cmds aggregate only (no activity log entry), and only
        when the whole-number % differs from what the slider holds, so it
        doesn't write every loop.
        """
        slider = self.ui.target_percent
        desired = round(self.percent_open)
        try:
            current = slider.value
        except KeyError:
            current = None
        if current != desired:
            await slider.set(desired, log_update=False)

    async def set_remote_request(self, value: str):
        await self.set_tag(
            f"request_{self.controlled_remote_key}",
            value,
            self.hydraulic_controller_name,
        )

    @ui.handler("open_now")
    async def on_open_now(self, ctx, value):
        log.info("Open Now command received")
        await self.state.request_open()
        # process straight away rather than waiting for the next main loop
        await self.process_state()

    @ui.handler("close_now")
    async def on_close_now(self, ctx, value):
        log.info("Close Now command received")
        await self.state.request_close()
        await self.process_state()

    # auto_update off: the slider's stored value is the gate position, set by
    # _coerce_slider, not the requested target.
    @ui.handler("target_percent", auto_update=False)
    async def on_target_percent(self, ctx, value):
        try:
            target = _clamp_percent(float(value))
        except (TypeError, ValueError):
            log.warning(f"Ignoring invalid target percent: {value!r}")
            return
        log.info(f"Move To {target}% command received (currently {self.percent_open:.1f}%)")
        if self.state.state not in ("off", "error"):
            log.info("Gate is already operating; ignoring target")
            return

        # 0 and 100 run a full close/open so the estimate re-calibrates at the
        # limit; anything in between stops part way.
        if target >= 100:
            self.target_percent = None
            await self.state.request_open()
        elif target <= 0:
            self.target_percent = None
            await self.state.request_close()
        elif abs(target - self.percent_open) < 1:
            log.info("Already at target; nothing to do")
            return
        elif target > self.percent_open:
            self.target_percent = target
            await self.state.request_open()
        else:
            self.target_percent = target
            await self.state.request_close()
        await self.process_state()

    @ui.handler("cancel")
    async def on_cancel(self, ctx, value):
        log.info("Cancel command received")
        self.target_percent = None
        await self.state.stop()
        await self.process_state()

    def remote_state(self):
        return self.get_tag(self.controlled_remote_key, self.hydraulic_controller_name)

    def is_open_ready(self):
        return self.remote_state() == self.open_direction

    def is_close_ready(self):
        return self.remote_state() == self.close_direction

    def is_remote_off(self):
        return self.remote_state() == "off"
