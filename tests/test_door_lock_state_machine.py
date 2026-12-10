"""Discrete-event simulator & adversarial test suite for packages/door_lock/door_lock_control.yaml.

Evaluates the ACTUAL Jinja2 templates parsed from door_lock_control.yaml against:
  1. Synthetic adversarial failure-mode scenarios (joint arrival during 10s lock I/O,
     sleeping Wi-Fi drop in bed, indoor GPS jitter on home Wi-Fi, 1-second departure
     flicker, <unknown ssid>, 1st-floor store under apartment, 36m nearby store,
     elevator Wi-Fi reconnect 8s before door, manual key entry + lock from inside,
     iTag BLE disconnect NAN phantom click).
  2. Real 48-hour Home Assistant sensor history replay (when scratch dataset is present).
"""

from __future__ import annotations

import datetime
import json
import math
import pathlib
import sys
import unittest
from dataclasses import dataclass, field
from typing import Any

import jinja2
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
PACKAGE_YAML = REPO_ROOT / "packages" / "door_lock" / "door_lock_control.yaml"
SCRATCH_SIM_DIR = pathlib.Path(r"C:\Users\zap\.gemini\antigravity\scratch\door_lock_sim")
SCRATCH_SIM_6D_DIR = pathlib.Path(r"C:\Users\zap\.gemini\antigravity\scratch\door_lock_sim_6d")

HOME_LAT = 55.86089456342715
HOME_LON = 37.5423350930214
MSK = datetime.timezone(datetime.timedelta(hours=3))


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def offset_latlon(meters_north: float, meters_east: float = 0.0) -> tuple[float, float]:
    dlat = meters_north / 111320.0
    dlon = meters_east / (111320.0 * math.cos(math.radians(HOME_LAT)))
    return (HOME_LAT + dlat, HOME_LON + dlon)


@dataclass
class StateObj:
    entity_id: str
    state: str
    attributes: dict[str, Any] = field(default_factory=dict)
    last_changed: datetime.datetime = field(
        default_factory=lambda: datetime.datetime(2026, 12, 2, 0, 0, tzinfo=datetime.timezone.utc)
    )
    last_updated: datetime.datetime = field(
        default_factory=lambda: datetime.datetime(2026, 12, 2, 0, 0, tzinfo=datetime.timezone.utc)
    )


class StatesProxy:
    """Mimics real HA Core AllStates: `eid in states` is False for entity_ids (checks domains only); `states[eid]` returns StateObj | None."""

    def __init__(self, store: dict[str, StateObj]):
        self._store = store

    def __call__(self, entity_id: str) -> str:
        obj = self._store.get(entity_id)
        return obj.state if obj is not None else "unknown"

    def __contains__(self, domain_name: str) -> bool:
        return any(k.startswith(domain_name + ".") for k in self._store)

    def __getitem__(self, entity_id: str) -> StateObj | None:
        return self._store.get(entity_id)

    def __getattr__(self, domain: str):
        return _DomainProxy(self._store, domain)


class _DomainProxy:
    def __init__(self, store: dict[str, StateObj], domain: str):
        self._store = store
        self._domain = domain

    def __getattr__(self, obj_id: str) -> StateObj | None:
        eid = f"{self._domain}.{obj_id}"
        return self._store.get(eid)


class HASimulator:
    """Discrete-event Home Assistant simulator running REAL templates from door_lock_control.yaml."""

    def __init__(self, start_time: datetime.datetime | None = None):
        self.cfg = yaml.safe_load(PACKAGE_YAML.read_text(encoding="utf-8"))
        self.env = jinja2.Environment(undefined=jinja2.ChainableUndefined)
        self._tpl_cache: dict[str, jinja2.Template] = {}
        self.now_dt: datetime.datetime = start_time or datetime.datetime(
            2026, 12, 4, 4, 0, 0, tzinfo=datetime.timezone.utc
        )
        self.store: dict[str, StateObj] = {}
        self.events_log: list[tuple[datetime.datetime, str, str]] = []
        self.unlock_calls: list[tuple[datetime.datetime, str]] = []
        self.arm_events: list[tuple[datetime.datetime, str]] = []

        # Pending timers
        self.arm_wait_deadlines: dict[str, datetime.datetime] = {}  # member -> deadline
        self.wifi_settled_since: dict[str, datetime.datetime | None] = {m: None for m in ("zap", "masy", "eva")}
        self.away_off_since: dict[str, datetime.datetime | None] = {m: None for m in ("zap", "masy", "eva")}
        self.lock_busy_until: datetime.datetime | None = None
        self.lock_target_state: str | None = None
        self.arrival_queue: list[str] = []
        self.arrival_busy_until: datetime.datetime | None = None

        # Extract exact Jinja templates from YAML
        self.away_templates: dict[str, str] = {}
        for blk in self.cfg["template"]:
            for bs in blk.get("binary_sensor", []):
                uid = bs["unique_id"]
                if uid == "door_lock_zap_away":
                    self.away_templates["zap"] = bs["state"]
                elif uid == "door_lock_masy_away":
                    self.away_templates["masy"] = bs["state"]
                elif uid == "door_lock_eva_away":
                    self.away_templates["eva"] = bs["state"]
            for s in blk.get("sensor", []):
                if s["unique_id"] == "door_lock_approaching_member":
                    self.approaching_template = s["state"]

        self.auto_by_alias = {a["alias"]: a for a in self.cfg["automation"]}
        self.script_by_name = self.cfg["script"]
        self._init_default_states()

    def _init_default_states(self):
        t0 = self.now_dt - datetime.timedelta(hours=4)
        defaults = [
            ("zone.home", "0", {"latitude": HOME_LAT, "longitude": HOME_LON, "radius": 100}),
            ("lock.sherlock_m1", "locked", {"last_action": "lock_ok"}),
            ("input_boolean.door_lock_auto_unlock_enabled", "on", {}),
            ("input_boolean.door_lock_require_exterior_person", "off", {}),
            ("input_boolean.door_lock_notify_on_auto_unlock", "on", {}),
            ("input_boolean.door_lock_zap_armed", "off", {}),
            ("input_boolean.door_lock_masy_armed", "off", {}),
            ("input_boolean.door_lock_eva_armed", "off", {}),
            ("input_number.door_lock_unlock_distance_m", "8.0", {"unit_of_measurement": "m"}),
            ("input_number.door_lock_unlock_rssi_dbm", "-68.0", {"unit_of_measurement": "dBm"}),
            ("input_number.door_lock_away_arm_minutes", "2.0", {"unit_of_measurement": "min"}),
            ("input_number.door_lock_unlock_cooldown_sec", "90.0", {"unit_of_measurement": "s"}),
            ("input_number.door_lock_home_gps_radius_m", "26.0", {"unit_of_measurement": "m"}),
            ("input_text.door_lock_home_wifi_ssids", "putinvor", {}),
            ("input_text.door_lock_zap_away_trackers", "person.zap, device_tracker.zapphone_2", {}),
            ("input_text.door_lock_masy_away_trackers", "person.masy, device_tracker.masy_2", {}),
            ("input_text.door_lock_eva_away_trackers", "person.eva, device_tracker.eva", {}),
            ("input_text.door_lock_zap_ble_sensors", "sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", {}),
            ("input_text.door_lock_masy_ble_sensors", "sensor.bermuda_8779e4cd780b454fba48c48a719d242c_100_40004_distance", {}),
            ("input_text.door_lock_eva_ble_sensors", "sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", {}),
            ("input_text.door_lock_stationary_ble_ignore", "", {}),
            ("input_datetime.door_lock_last_auto_unlock", "2026-12-01 00:00:00", {}),
            ("input_datetime.door_lock_zap_last_arrival", "unknown", {}),
            ("input_datetime.door_lock_masy_last_arrival", "unknown", {}),
            ("input_datetime.door_lock_eva_last_arrival", "unknown", {}),
            ("input_datetime.door_lock_last_exterior_activity", "unknown", {}),
            ("person.zap", "home", {}),
            ("person.masy", "home", {}),
            ("person.eva", "home", {}),
            ("device_tracker.zapphone_2", "home", {"latitude": HOME_LAT, "longitude": HOME_LON, "gps_accuracy": 12.0}),
            ("device_tracker.masy_2", "home", {"latitude": HOME_LAT, "longitude": HOME_LON, "gps_accuracy": 12.0}),
            ("device_tracker.eva", "home", {"latitude": HOME_LAT, "longitude": HOME_LON, "gps_accuracy": 12.0}),
            ("sensor.zapphone_wi_fi_connection_2", "putinvor", {}),
            ("binary_sensor.zapphone_wi_fi_state_2", "on", {}),
            ("sensor.masy_wi_fi_connection_2", "putinvor", {}),
            ("binary_sensor.masy_wi_fi_state_2", "on", {}),
            ("sensor.eva_wi_fi_connection", "putinvor", {}),
            ("binary_sensor.eva_wi_fi_state", "on", {}),
            ("sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", "unknown", {"unit_of_measurement": "m"}),
            ("sensor.bermuda_8779e4cd780b454fba48c48a719d242c_100_40004_distance", "unknown", {"unit_of_measurement": "m"}),
            ("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "unknown", {"unit_of_measurement": "m"}),
            ("binary_sensor.door_lock_zap_away", "off", {}),
            ("binary_sensor.door_lock_masy_away", "off", {}),
            ("binary_sensor.door_lock_eva_away", "off", {}),
            ("sensor.door_lock_approaching_member", "none", {}),
            ("binary_sensor.kvartira_motion", "off", {}),
            ("binary_sensor.kvartira_person_occupancy", "off", {}),
            ("binary_sensor.delivery_zone_person_occupancy", "off", {}),
            ("binary_sensor.wt32_eth01_bluetooth_proxy_knopka_itag_sviaz", "on", {}),
            ("event.wt32_eth01_bluetooth_proxy_knopka_itag_nazhatie", t0.isoformat(), {"event_type": "single"}),
        ]
        for eid, st, attrs in defaults:
            self.store[eid] = StateObj(eid, st, dict(attrs), t0, t0)

    def render(self, tpl_str: str, extra: dict[str, Any] | None = None) -> str:
        states_proxy = StatesProxy(self.store)

        def is_state(eid: str, val: str) -> bool:
            return states_proxy(eid) == val

        def state_attr(eid: str, attr: str):
            obj = self.store.get(eid)
            return obj.attributes.get(attr) if obj else None

        def has_value(eid: str) -> bool:
            return states_proxy(eid) not in ("unknown", "unavailable", "")

        def as_timestamp(val: Any, default: float = 0.0) -> float:
            if val is None or val in ("unknown", "unavailable", ""):
                return default
            if isinstance(val, (int, float)):
                return float(val)
            if isinstance(val, datetime.datetime):
                return val.timestamp()
            try:
                s = str(val).strip()
                if len(s) == 19 and "T" not in s:
                    # Naive local MSK datetime from input_datetime
                    dt = datetime.datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=MSK)
                    return dt.timestamp()
                return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
            except Exception:
                return default

        def distance_fn(a: str, b: str) -> float | None:
            oa = self.store.get(a)
            ob = self.store.get(b)
            if not oa or not ob:
                return None
            la, loa = oa.attributes.get("latitude"), oa.attributes.get("longitude")
            lb, lob = ob.attributes.get("latitude"), ob.attributes.get("longitude")
            if None in (la, loa, lb, lob):
                return None
            return haversine_km(float(la), float(loa), float(lb), float(lob))

        ctx = {
            "states": states_proxy,
            "is_state": is_state,
            "state_attr": state_attr,
            "has_value": has_value,
            "as_timestamp": as_timestamp,
            "now": lambda: self.now_dt.astimezone(MSK),
            "distance": distance_fn,
        }
        if extra:
            ctx.update(extra)
        tpl = self._tpl_cache.get(tpl_str)
        if tpl is None:
            tpl = self.env.from_string(tpl_str)
            self._tpl_cache[tpl_str] = tpl
        return tpl.render(**ctx).strip()

    def set_state(
        self,
        eid: str,
        state: str,
        attrs: dict[str, Any] | None = None,
        ts: datetime.datetime | None = None,
        eval_automations: bool = True,
    ):
        if ts is not None:
            self.advance_to(ts)
        old = self.store.get(eid)
        old_state = old.state if old else None
        merged_attrs = dict(old.attributes) if old else {}
        if attrs is not None:
            merged_attrs.update(attrs)
        last_changed = self.now_dt if (old is None or state != old_state) else old.last_changed
        self.store[eid] = StateObj(eid, state, merged_attrs, last_changed, self.now_dt)
        if eval_automations:
            self._evaluate_step(changed_eid=eid, old_state=old_state, new_state=state)

    def advance_to(self, target_ts: datetime.datetime):
        """Process any intermediate scheduled timers up to target_ts."""
        while True:
            next_t = None
            next_kind = None
            next_arg = None

            if self.lock_busy_until and self.lock_busy_until <= target_ts:
                next_t, next_kind, next_arg = self.lock_busy_until, "lock_done", None

            for m, dl in list(self.arm_wait_deadlines.items()):
                if dl <= target_ts and (next_t is None or dl < next_t):
                    next_t, next_kind, next_arg = dl, "arm_timeout", m

            for m, since in self.wifi_settled_since.items():
                if since is not None:
                    dl = since + datetime.timedelta(minutes=3)
                    if dl <= target_ts and (next_t is None or dl < next_t):
                        next_t, next_kind, next_arg = dl, "wifi_settled", m

            for m, since in self.away_off_since.items():
                if since is not None:
                    dl = since + datetime.timedelta(minutes=15)
                    if dl <= target_ts and (next_t is None or dl < next_t):
                        next_t, next_kind, next_arg = dl, "away_settled", m

            if next_t is None:
                break

            self.now_dt = next_t
            if next_kind == "lock_done":
                self._finish_lock_io()
            elif next_kind == "arm_timeout":
                self._finish_arm_timeout(next_arg)
            elif next_kind == "wifi_settled":
                self.wifi_settled_since[next_arg] = None
                self._disarm_single(next_arg, reason="wifi_3m")
            elif next_kind == "away_settled":
                self.away_off_since[next_arg] = None
                self._disarm_single(next_arg, reason="away_15m")

        self.now_dt = target_ts

    def _finish_lock_io(self):
        target = self.lock_target_state
        self.lock_busy_until = None
        self.lock_target_state = None
        if target:
            action_name = "unlock_ok" if target == "unlocked" else "lock_ok"
            self.set_state("lock.sherlock_m1", target, {"last_action": action_name}, eval_automations=False)
            if target == "unlocked":
                # Post-motor disarm of anyone who walked up during the 9-14s motor spin!
                self._run_disarm_present_members()
            elif target == "locked":
                self._run_disarm_present_members(strict_indoor_only=True)
        # Drain queued arrivals (mode: queued!)
        self.arrival_busy_until = None
        while self.arrival_queue and self.arrival_busy_until is None:
            m = self.arrival_queue.pop(0)
            self._execute_arrival_for(m)
        self._recompute_templates()

    def _finish_arm_timeout(self, member: str):
        self.arm_wait_deadlines.pop(member, None)
        away_eid = f"binary_sensor.door_lock_{member}_away"
        if self.store[away_eid].state == "on":
            self._refresh_stationary_ble(member, "add")
            arm_eid = f"input_boolean.door_lock_{member}_armed"
            if self.store[arm_eid].state != "on":
                self.set_state(arm_eid, "on", eval_automations=False)
                self.arm_events.append((self.now_dt, member))
                self.events_log.append((self.now_dt, "ARM", member))
            self._recompute_templates()

    def _refresh_stationary_ble(self, member: str, mode_op: str):
        tpl = self.script_by_name["door_lock_refresh_stationary_ble_ignore"]["sequence"][0]["variables"]["new_ignore"]
        ble_ent = f"input_text.door_lock_{member}_ble_sensors"
        cur_raw = self.store["input_text.door_lock_stationary_ble_ignore"].state
        cur_list = [x.strip() for x in cur_raw.split(",") if x.strip()]
        mem_raw = self.store[ble_ent].state
        mem_list = [x.strip() for x in mem_raw.split(",") if x.strip()]
        new_val = self.render(
            tpl,
            {"cur_list": cur_list, "member_list": mem_list, "mode_op": mode_op},
        )
        self.set_state("input_text.door_lock_stationary_ble_ignore", new_val[:255], eval_automations=False)

    def _disarm_single(self, member: str, reason: str):
        arm_eid = f"input_boolean.door_lock_{member}_armed"
        if self.store[arm_eid].state == "on":
            self.set_state(arm_eid, "off", eval_automations=False)
            self.set_state(
                f"input_datetime.door_lock_{member}_last_arrival",
                self.now_dt.astimezone(MSK).strftime("%Y-%m-%d %H:%M:%S"),
                eval_automations=False,
            )
            self._refresh_stationary_ble(member, "remove")
            self.events_log.append((self.now_dt, f"DISARM({reason})", member))
            self._recompute_templates()

    def _run_disarm_present_members(self, primary_member: str = "", strict_indoor_only: bool = False):
        script = self.script_by_name["door_lock_disarm_present_members"]
        home_ssids_raw = self.store["input_text.door_lock_home_wifi_ssids"].state or "putinvor"
        home_ssids = [x.strip().lower() for x in home_ssids_raw.split(",") if x.strip()]
        repeat_cfg = script["sequence"][1]["repeat"]
        cond_tpl = repeat_cfg["sequence"][0]["if"][0]["value_template"]
        for item in repeat_cfg["for_each"]:
            res = self.render(
                cond_tpl,
                {
                    "repeat": {"item": item},
                    "primary_member": primary_member,
                    "strict_indoor_only": strict_indoor_only,
                    "home_ssids": home_ssids,
                },
            )
            if res.lower() == "true":
                self._disarm_single(item["id"], reason=f"present(primary={primary_member or 'none'})")

    def _enqueue_or_run_arrival(self, member: str, trig_eid: str = "sensor.door_lock_approaching_member"):
        """Models exact HA Core mode: queued semantics: evaluate condition BEFORE queuing, execute action on dequeue!"""
        auto = self.auto_by_alias["door_lock_auto_unlock_on_arrival"]
        for cond in auto["condition"]:
            if cond["condition"] == "state":
                if self.store[cond["entity_id"]].state != cond["state"]:
                    return
            elif cond["condition"] == "template":
                if self.render(cond["value_template"], {"member": member, "trigger": {"entity_id": trig_eid}}).lower() != "true":
                    return
        if self.arrival_busy_until is not None and self.now_dt < self.arrival_busy_until:
            if len(self.arrival_queue) < 10:
                self.arrival_queue.append(member)
        else:
            self._execute_arrival_for(member)

    def _execute_arrival_for(self, member: str):
        auto = self.auto_by_alias["door_lock_auto_unlock_on_arrival"]
        outer_if = auto["action"][0]
        if self.render(outer_if["if"][0]["value_template"], {"member": member}).lower() != "true":
            return

        # Render live variables after dequeue (matches exact v2.1.0 YAML!)
        vars_cfg = outer_if["then"][0]["variables"]
        ctx = {"member": member}
        for k in ("live_cd", "live_last", "lock_st", "lock_age", "can_spin", "just_unlocked"):
            ctx[k] = self.render(vars_cfg[k], ctx)

        can_spin = ctx["can_spin"].lower() == "true"
        just_unlocked = ctx["just_unlocked"].lower() == "true"

        if can_spin:
            self._run_disarm_present_members(primary_member=member)
            self.set_state(
                "input_datetime.door_lock_last_auto_unlock",
                self.now_dt.astimezone(MSK).strftime("%Y-%m-%d %H:%M:%S"),
                eval_automations=False,
            )
            self.set_state("lock.sherlock_m1", "unlocking", eval_automations=False)
            self.lock_busy_until = self.now_dt + datetime.timedelta(seconds=10)
            self.lock_target_state = "unlocked"
            self.arrival_busy_until = self.lock_busy_until
            self.unlock_calls.append((self.now_dt, member))
            self.events_log.append((self.now_dt, "AUTO_UNLOCK", member))
        elif just_unlocked:
            self._run_disarm_present_members(primary_member=member)

    def _recompute_templates(self):
        # 1. Recompute away sensors
        for m in ("zap", "masy", "eva"):
            eid = f"binary_sensor.door_lock_{m}_away"
            old_val = self.store[eid].state
            new_val = "on" if self.render(self.away_templates[m]).lower() == "true" else "off"
            if new_val != old_val:
                self.store[eid] = StateObj(eid, new_val, {}, self.now_dt, self.now_dt)
                if old_val == "off" and new_val == "on":
                    # Start continuous wait_for_trigger(to: off, timeout: arm_minutes)
                    arm_min = int(float(self.store["input_number.door_lock_away_arm_minutes"].state))
                    self.arm_wait_deadlines[m] = self.now_dt + datetime.timedelta(minutes=arm_min)
                    self.away_off_since[m] = None
                elif new_val == "off":
                    # Immediately cancels wait_for_trigger! (Invariant I2)
                    self.arm_wait_deadlines.pop(m, None)
                    self.away_off_since[m] = self.now_dt

        # 2. Track 3-minute continuous home Wi-Fi for each member
        home_ssids_raw = self.store["input_text.door_lock_home_wifi_ssids"].state or "putinvor"
        home_ssids = [x.strip().lower() for x in home_ssids_raw.split(",") if x.strip()]
        wifi_map = {
            "zap": "sensor.zapphone_wi_fi_connection_2",
            "masy": "sensor.masy_wi_fi_connection_2",
            "eva": "sensor.eva_wi_fi_connection",
        }
        for m, w_eid in wifi_map.items():
            on_home = self.store[w_eid].state.strip().lower() in home_ssids
            if on_home:
                if self.wifi_settled_since[m] is None:
                    self.wifi_settled_since[m] = self.now_dt
            else:
                self.wifi_settled_since[m] = None

        # 3. Recompute approaching_member
        old_app = self.store["sensor.door_lock_approaching_member"].state
        new_app = self.render(self.approaching_template)
        if new_app != old_app:
            self.store["sensor.door_lock_approaching_member"] = StateObj(
                "sensor.door_lock_approaching_member", new_app, {}, self.now_dt, self.now_dt
            )
            if new_app in ("zap", "masy", "eva"):
                self._enqueue_or_run_arrival(new_app)
                # Re-check approaching_member after disarming primary
                next_app = self.render(self.approaching_template)
                if next_app != self.store["sensor.door_lock_approaching_member"].state:
                    self.store["sensor.door_lock_approaching_member"] = StateObj(
                        "sensor.door_lock_approaching_member", next_app, {}, self.now_dt, self.now_dt
                    )
                    if next_app in ("zap", "masy", "eva"):
                        self._enqueue_or_run_arrival(next_app)

    def _evaluate_step(self, changed_eid: str, old_state: str | None, new_state: str):
        # Mirror automation.door_lock_track_exterior_activity
        if changed_eid in (
            "binary_sensor.kvartira_motion",
            "binary_sensor.kvartira_person_occupancy",
            "binary_sensor.delivery_zone_person_occupancy",
        ) and old_state == "off" and new_state == "on":
            self.set_state(
                "input_datetime.door_lock_last_exterior_activity",
                self.now_dt.astimezone(MSK).strftime("%Y-%m-%d %H:%M:%S"),
                eval_automations=False,
            )
        elif changed_eid == "binary_sensor.kvartira_motion" and old_state == "on" and new_state == "off":
            prev_ext = self.store.get("input_datetime.door_lock_last_exterior_activity")
            # Track motion_end only if motion lasted >= 65s
            if hasattr(self, "_motion_on_ts") and self._motion_on_ts is not None:
                if (self.now_dt - self._motion_on_ts).total_seconds() >= 65:
                    self.set_state(
                        "input_datetime.door_lock_last_exterior_activity",
                        self.now_dt.astimezone(MSK).strftime("%Y-%m-%d %H:%M:%S"),
                        eval_automations=False,
                    )
            self._motion_on_ts = None
        if changed_eid == "binary_sensor.kvartira_motion" and new_state == "on" and old_state != "on":
            self._motion_on_ts = self.now_dt

        if changed_eid == "lock.sherlock_m1" and new_state == "locked" and old_state not in (None, "unknown", "unavailable"):
            self._run_disarm_present_members(strict_indoor_only=True)
        self._recompute_templates()
        if changed_eid in (
            "binary_sensor.kvartira_motion",
            "binary_sensor.kvartira_person_occupancy",
            "binary_sensor.delivery_zone_person_occupancy",
        ) and new_state == "on":
            cur_app = self.store["sensor.door_lock_approaching_member"].state
            if cur_app in ("zap", "masy", "eva"):
                self._enqueue_or_run_arrival(cur_app, trig_eid=changed_eid)

    def trigger_itag_button(self) -> bool:
        """Evaluate exact YAML conditions for door_lock_ble_button_unlock."""
        auto = self.auto_by_alias["door_lock_ble_button_unlock"]
        prev = self.store["event.wt32_eth01_bluetooth_proxy_knopka_itag_nazhatie"]
        new_obj = StateObj(
            prev.entity_id,
            self.now_dt.isoformat(),
            {"event_type": "single"},
            self.now_dt,
            self.now_dt,
        )
        self.store[prev.entity_id] = new_obj
        trig = {
            "platform": "state",
            "entity_id": prev.entity_id,
            "from_state": prev,
            "to_state": new_obj,
            "payload": None,
        }
        for cond in auto["condition"]:
            if self.render(cond["value_template"], {"trigger": trig}).lower() != "true":
                return False
        return True


class TestDoorLockStateMachine(unittest.TestCase):
    def test_01_sleeping_wifi_drop_at_0706_never_arms(self):
        """Exact replay of 2026-12-04 07:06:46: Wi-Fi drops in bed for 53 min at 6.1m."""
        sim = HASimulator()
        lat, lon = offset_latlon(6.1)
        sim.set_state("device_tracker.zapphone_2", "home", {"latitude": lat, "longitude": lon, "gps_accuracy": 12.0})
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=53))
        self.assertEqual(sim.store["binary_sensor.door_lock_zap_away"].state, "off")
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "off")
        # Walk past door to bathroom -> MUST NOT unlock!
        sim.set_state("sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", "3.0")
        self.assertEqual(len(sim.unlock_calls), 0)

    def test_02_indoor_gps_jitter_26m_on_putinvor_never_arms(self):
        """Exact replay of 2026-12-04 08:40: masy at home on putinvor with 26.2m GPS drift."""
        sim = HASimulator()
        lat, lon = offset_latlon(26.2)
        sim.set_state("device_tracker.masy_2", "home", {"latitude": lat, "longitude": lon, "gps_accuracy": 15.0})
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=5))
        self.assertEqual(sim.store["binary_sensor.door_lock_masy_away"].state, "off")
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "off")

    def test_03_unknown_ssid_glitch_never_arms(self):
        """Exact replay of 2026-12-02 18:49: Android reports <unknown ssid>."""
        sim = HASimulator()
        sim.set_state("sensor.masy_wi_fi_connection_2", "<unknown ssid>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=5))
        self.assertEqual(sim.store["binary_sensor.door_lock_masy_away"].state, "off")
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "off")

    def test_04_departure_flicker_does_not_arm(self):
        """Invariant I2: 1-second return to off during 2-minute window cancels arming."""
        sim = HASimulator()
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "<not connected>")
        sim.set_state("person.zap", "not_home")
        sim.set_state("device_tracker.zapphone_2", "not_home")
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=90))
        # Flicker back to home Wi-Fi for 1 second -> zap_away returns to off!
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "putinvor")
        sim.set_state("person.zap", "home")
        sim.set_state("device_tracker.zapphone_2", "home")
        self.assertEqual(sim.store["binary_sensor.door_lock_zap_away"].state, "off")
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=1))
        # Back to away for 35s -> total since first away = 126s, but continuous = 35s < 120s!
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "<not connected>")
        sim.set_state("person.zap", "not_home")
        sim.set_state("device_tracker.zapphone_2", "not_home")
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=35))
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "off")
        # After full continuous 120s from second away -> arms!
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=90))
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "on")

    def test_05_nearby_36m_store_trip_arms_and_unlocks_once(self):
        """Exact replay of 2026-12-02 15:03-15:33 store trip 36m away inside 100m zone.home."""
        sim = HASimulator()
        # Walk past door & lock
        sim.set_state("sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", "5.0")
        sim.set_state("lock.sherlock_m1", "locked")
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=30))
        sim.set_state("sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", "unknown")
        # In store 36.6m away (person/device_tracker stay 'home'!)
        lat, lon = offset_latlon(36.6)
        sim.set_state("device_tracker.zapphone_2", "home", {"latitude": lat, "longitude": lon, "gps_accuracy": 11.0})
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "on")
        # Return 25 min later -> exterior camera sees person + Bermuda sees 5.8m
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=25))
        sim.set_state("binary_sensor.kvartira_motion", "on")
        sim.set_state("sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", "5.8")
        self.assertEqual(len(sim.unlock_calls), 1)
        self.assertEqual(sim.unlock_calls[0][1], "zap")
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "off")

    def test_06_first_floor_store_directly_under_apartment_arms(self):
        """Walking out front door (locking it) to 1st-floor Ozon PVZ at 8m horizontal GPS distance."""
        sim = HASimulator()
        sim.set_state("sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", "3.0")
        sim.set_state("lock.sherlock_m1", "unlocked")
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=10))
        sim.set_state("lock.sherlock_m1", "locked")
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=20))
        sim.set_state("sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", "unknown")
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=30))
        # Wi-Fi drops in elevator/1st floor, GPS still 8m
        lat, lon = offset_latlon(8.0)
        sim.set_state("device_tracker.zapphone_2", "home", {"latitude": lat, "longitude": lon, "gps_accuracy": 15.0})
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "on")
        # Stay at 1st floor 20 minutes -> hysteresis keeps away == on!
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=20))
        self.assertEqual(sim.store["binary_sensor.door_lock_zap_away"].state, "on")
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "on")

    def test_06b_moscow_gps_spoofing_15km_on_home_wifi_never_arms(self):
        """Exact replay of 2026-12-03 06:48 AM Moscow GPS spoofing (14.6km away while on putinvor)."""
        sim = HASimulator()
        lat, lon = offset_latlon(14602.0)
        sim.set_state("person.zap", "not_home")
        sim.set_state("device_tracker.zapphone_2", "not_home", {"latitude": lat, "longitude": lon, "gps_accuracy": 24.0})
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=10))
        self.assertEqual(sim.store["binary_sensor.door_lock_zap_away"].state, "off")
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "off")

    def test_07_joint_arrival_0832_masy_and_eva_no_double_unlock_at_0839(self):
        """Exact replay of 2026-12-04 08:32 & 08:39: masy and eva arrive 2s apart during 10s lock.unlock."""
        sim = HASimulator()
        # Both away & armed
        for m, dt_e, w_e in [
            ("masy", "device_tracker.masy_2", "sensor.masy_wi_fi_connection_2"),
            ("eva", "device_tracker.eva", "sensor.eva_wi_fi_connection"),
        ]:
            sim.set_state(f"person.{m}", "not_home")
            sim.set_state(dt_e, "not_home")
            sim.set_state(w_e, "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "on")
        self.assertEqual(sim.store["input_boolean.door_lock_eva_armed"].state, "on")

        # 08:32:46 masy hits 3.2m on exterior landing -> starts 10s unlock!
        sim.set_state("binary_sensor.kvartira_motion", "on")
        sim.set_state("person.masy", "home")
        sim.set_state("person.eva", "home")
        sim.set_state("sensor.bermuda_8779e4cd780b454fba48c48a719d242c_100_40004_distance", "3.2")
        self.assertEqual(len(sim.unlock_calls), 1)
        self.assertEqual(sim.store["lock.sherlock_m1"].state, "unlocking")

        # 08:32:48 (+2s, WHILE lock is still unlocking!) eva hits 5.4m
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=2))
        sim.set_state("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "5.4")
        # Finish 10s unlock
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=10))
        self.assertEqual(sim.store["lock.sherlock_m1"].state, "unlocked")
        # BOTH masy_armed AND eva_armed MUST be off!
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "off")
        self.assertEqual(sim.store["input_boolean.door_lock_eva_armed"].state, "off")
        self.assertEqual(len(sim.unlock_calls), 1)

        # 6 minutes later (08:38:50), eva walks away then back to 4.0m inside apartment -> MUST NOT unlock!
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        sim.set_state("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "unknown")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        sim.set_state("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "4.0")
        self.assertEqual(len(sim.unlock_calls), 1)

    def test_08_elevator_wifi_reconnect_8s_before_door_still_unlocks(self):
        """Exact replay of 2026-12-03 16:35:50: eva connects to putinvor 8s before reaching door."""
        sim = HASimulator()
        sim.set_state("person.eva", "not_home")
        sim.set_state("device_tracker.eva", "not_home")
        sim.set_state("sensor.eva_wi_fi_connection", "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        self.assertEqual(sim.store["input_boolean.door_lock_eva_armed"].state, "on")
        # Reconnects to putinvor in elevator
        sim.set_state("person.eva", "home")
        sim.set_state("device_tracker.eva", "home")
        sim.set_state("sensor.eva_wi_fi_connection", "putinvor")
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=20))
        # Still armed because 3-minute Wi-Fi settled timer hasn't expired!
        self.assertEqual(sim.store["input_boolean.door_lock_eva_armed"].state, "on")
        sim.set_state("binary_sensor.kvartira_motion", "on")
        sim.set_state("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "4.5")
        self.assertEqual(len(sim.unlock_calls), 1)

    def test_09_manual_key_entry_disarms_after_3min_wifi_or_lock(self):
        """Returning via physical key disarms on lock.locked or 3min on putinvor."""
        sim = HASimulator()
        sim.set_state("person.zap", "not_home")
        sim.set_state("device_tracker.zapphone_2", "not_home")
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "on")
        # Enters by key (BLE off/missed), connects to putinvor
        sim.set_state("person.zap", "home")
        sim.set_state("device_tracker.zapphone_2", "home")
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "putinvor")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3, seconds=1))
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "off")

    def test_10_itag_disconnect_phantom_blocked(self):
        """Exact replay of 2026-12-03 01:07:16: iTag event 400ms after sviaz -> off MUST be rejected."""
        sim = HASimulator()
        sim.set_state("binary_sensor.wt32_eth01_bluetooth_proxy_knopka_itag_sviaz", "off")
        sim.advance_to(sim.now_dt + datetime.timedelta(milliseconds=400))
        self.assertFalse(sim.trigger_itag_button())
        # Reconnect + click after 1s -> still rejected (< 2.5s)
        sim.set_state("binary_sensor.wt32_eth01_bluetooth_proxy_knopka_itag_sviaz", "on")
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=1))
        self.assertFalse(sim.trigger_itag_button())
        # Real click after 5s of stable connection -> accepted!
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=5))
        self.assertTrue(sim.trigger_itag_button())

    def test_11_real_48h_home_assistant_replay(self):
        """Replay ALL 48 hours of real sensor history (2026-12-02 08:50 -> 2026-12-04 08:53 MSK)."""
        p1 = SCRATCH_SIM_DIR / "history_48h.json"
        p2 = SCRATCH_SIM_DIR / "history_48h_part2.json"
        if not (p1.exists() and p2.exists()):
            self.skipTest("48h scratch history files not present")

        raw1 = json.loads(p1.read_text(encoding="utf-8"))["history"]
        raw2 = json.loads(p2.read_text(encoding="utf-8"))["history"]

        # Merge all timeline points from 2026-12-02 15:46:10 MSK (after Wi-Fi sensors were enabled) to 2026-12-04 08:50 MSK
        # PLUS test the 12-02 15:00-15:36 store trip separately in test_05 (since Wi-Fi sensors were disabled before 15:46).
        start_replay = datetime.datetime(2026, 12, 2, 12, 46, 10, tzinfo=datetime.timezone.utc)  # 15:46:10 MSK
        all_pts: list[tuple[datetime.datetime, str, str, dict[str, Any]]] = []
        skip_eids = {
            "lock.sherlock_m1",
            "event.wt32_eth01_bluetooth_proxy_knopka_itag_nazhatie",
            "binary_sensor.wt32_eth01_bluetooth_proxy_knopka_itag_sviaz",
        }
        seen = set()
        for series in raw1 + raw2:
            if not series:
                continue
            eid = series[0]["entity_id"]
            if eid in skip_eids:
                continue
            for pt in series:
                ts_str = pt.get("last_updated") or pt["last_changed"]
                ts = datetime.datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                if ts < start_replay:
                    continue
                key = (ts, eid, pt["state"])
                if key in seen:
                    continue
                seen.add(key)
                all_pts.append((ts, eid, pt["state"], pt.get("attributes", {})))

        all_pts.sort(key=lambda x: x[0])
        sim = HASimulator(start_time=start_replay)
        # Initial real state at 15:46:10 MSK on 2026-12-02: zap=home, masy=away(armed), eva=away(armed)
        sim.set_state("person.masy", "not_home", eval_automations=False)
        sim.set_state("device_tracker.masy_2", "not_home", {"latitude": 55.7145, "longitude": 37.7202, "gps_accuracy": 100.0}, eval_automations=False)
        sim.set_state("sensor.masy_wi_fi_connection_2", "Keenetic", eval_automations=False)
        sim.set_state("binary_sensor.door_lock_masy_away", "on", eval_automations=False)
        sim.set_state("input_boolean.door_lock_masy_armed", "on", eval_automations=False)
        sim.set_state("person.eva", "not_home", eval_automations=False)
        sim.set_state("device_tracker.eva", "not_home", {"latitude": 55.8644, "longitude": 37.5409, "gps_accuracy": 100.0}, eval_automations=False)
        sim.set_state("sensor.eva_wi_fi_connection", "<not connected>", eval_automations=False)
        sim.set_state("binary_sensor.door_lock_eva_away", "on", eval_automations=False)
        sim.set_state("input_boolean.door_lock_eva_armed", "on", eval_automations=False)

        for ts, eid, st, attrs in all_pts:
            if st in ("unavailable",) and eid.startswith(("person.", "device_tracker.", "sensor.", "binary_sensor.")):
                # Ignore transient HA integration reload unavailable glitches unless real
                pass
            sim.set_state(eid, st, attrs, ts=ts, eval_automations=True)

        print("\n=== 48H REAL REPLAY ARM EVENTS ===")
        for ts, m in sim.arm_events:
            print(f"  ARM: {ts.astimezone(MSK).strftime('%m-%d %H:%M:%S')} | {m}")
        print("=== 48H REAL REPLAY AUTO-UNLOCK EVENTS ===")
        for ts, m in sim.unlock_calls:
            print(f"  UNLOCK: {ts.astimezone(MSK).strftime('%m-%d %H:%M:%S')} | {m}")

        # Verify ZERO false arms for zap on Dec 3 (06:48 Moscow GPS spoofing) AND Dec 4 (07:06 sleeping Wi-Fi drop)!
        zap_false_arms = [
            ts.astimezone(MSK).strftime("%m-%d %H:%M")
            for ts, m in sim.arm_events
            if m == "zap" and ts.astimezone(MSK).date() in (datetime.date(2026, 12, 3), datetime.date(2026, 12, 4))
        ]
        self.assertEqual(zap_false_arms, [], f"False zap arm on Dec 3/4: {zap_false_arms}")

        # Verify ZERO false unlocks on 12-04 after 08:33 (specifically 08:38:50 eva inside apartment!)
        dec4_unlocks = [(ts.astimezone(MSK).strftime("%H:%M:%S"), m) for ts, m in sim.unlock_calls if ts.astimezone(MSK).date() == datetime.date(2026, 12, 4)]
        self.assertEqual(len(dec4_unlocks), 1, f"Expected exactly 1 unlock on Dec 4 (08:32 joint arrival), got: {dec4_unlocks}")

        # Verify ALL real arrivals unlocked cleanly (12-02 18:47, 12-02 19:21, 12-03 13:28, 12-03 16:36, 12-04 08:32)
        self.assertEqual(len(sim.unlock_calls), 5, f"Expected 5 real arrivals across 41h, got {len(sim.unlock_calls)}: {[(t.astimezone(MSK).strftime('%m-%d %H:%M'), m) for t, m in sim.unlock_calls]}")

    def test_12_another_member_locking_door_never_arms_sleeping_person(self):
        """Adversarial CRITICAL #1A: zap leaves & locks door while masy sleeps with <not connected> Wi-Fi."""
        sim = HASimulator()
        # Masy has been sleeping in bedroom for hours (bermuda=unknown, Wi-Fi slept)
        sim.set_state("sensor.masy_wi_fi_connection_2", "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=20))
        # Zap walks out and locks door!
        sim.set_state("lock.sherlock_m1", "unlocked", {"last_action": "unlock_ok"})
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=5))
        sim.set_state("lock.sherlock_m1", "locked", {"last_action": "lock_ok"})
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=5))
        # Masy MUST NOT arm because masy's own BLE never passed the front door!
        self.assertEqual(sim.store["binary_sensor.door_lock_masy_away"].state, "off")
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "off")

    def test_13_ha_restart_restoring_locked_state_never_arms_sleeping_person(self):
        """Adversarial CRITICAL #1B: HA restart sets lock.last_changed=boot with last_action=None."""
        sim = HASimulator()
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "<not connected>")
        # Simulate HA RestoreEntity boot: state='locked', last_action=None, fresh bermuda transition
        sim.set_state("lock.sherlock_m1", "unavailable", {"last_action": None})
        sim.set_state("lock.sherlock_m1", "locked", {"last_action": None})
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=5))
        self.assertEqual(sim.store["binary_sensor.door_lock_zap_away"].state, "off")
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "off")

    def test_14_queued_arrival_reads_live_cooldown_not_stale_last_ts(self):
        """Adversarial HIGH #3: 2nd queued member cannot double-unlock even if lock was already unlocked/jammed."""
        sim = HASimulator()
        for m, dt_e, w_e in [
            ("masy", "device_tracker.masy_2", "sensor.masy_wi_fi_connection_2"),
            ("eva", "device_tracker.eva", "sensor.eva_wi_fi_connection"),
        ]:
            sim.set_state(f"person.{m}", "not_home")
            sim.set_state(dt_e, "not_home")
            sim.set_state(w_e, "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        # Force both already at door in same tick; lock unlocks for masy, queues eva
        sim.set_state("binary_sensor.kvartira_motion", "on")
        sim.set_state("sensor.bermuda_8779e4cd780b454fba48c48a719d242c_100_40004_distance", "3.0")
        sim.set_state("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "4.0")
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=15))
        self.assertEqual(len(sim.unlock_calls), 1)
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "off")
        self.assertEqual(sim.store["input_boolean.door_lock_eva_armed"].state, "off")

    def test_15_frigate_camera_gate_triggers_unlock_after_ble(self):
        """Adversarial HIGH #4: when require_exterior_person=on and BLE hits 2s before camera, camera triggers unlock."""
        sim = HASimulator()
        sim.set_state("input_boolean.door_lock_require_exterior_person", "on")
        sim.set_state("person.zap", "not_home")
        sim.set_state("device_tracker.zapphone_2", "not_home")
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        # BLE sees zap 2s before camera
        sim.set_state("sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", "5.0")
        self.assertEqual(len(sim.unlock_calls), 0)
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "on")
        # 2s later camera spots person -> MUST immediately unlock (no deadlock!)
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=2))
        sim.set_state("binary_sensor.kvartira_person_occupancy", "on")
        self.assertEqual(len(sim.unlock_calls), 1)
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "off")

    def test_16_ha_schema_no_templated_entity_id_in_triggers_or_waits(self):
        """HA Core rejects Jinja templates in trigger/wait_for_trigger entity_id AND `'eid' in states` is always False!"""
        raw_text = PACKAGE_YAML.read_text(encoding="utf-8")
        self.assertNotIn(" in states", raw_text, "Real HA AllStates.__contains__ checks domains only! Use `states[eid] is not none`.")
        cfg = yaml.safe_load(raw_text)

        def walk(node, path=""):
            if isinstance(node, dict):
                for k in ("trigger", "triggers", "wait_for_trigger"):
                    if k in node and isinstance(node[k], list):
                        for idx, trig in enumerate(node[k]):
                            if isinstance(trig, dict) and "entity_id" in trig:
                                eids = trig["entity_id"]
                                if isinstance(eids, str):
                                    eids = [eids]
                                for e in eids:
                                    self.assertNotIn("{{", str(e), f"Templated entity_id forbidden in {path}.{k}[{idx}]: {e}")
                for k, v in node.items():
                    walk(v, f"{path}.{k}")
            elif isinstance(node, list):
                for idx, v in enumerate(node):
                    walk(v, f"{path}[{idx}]")

        walk(cfg)

    def test_17_stale_eva_tracker_1641_to_1801_zero_false_arms_and_unlocks(self):
        """Exact replay of 2026-12-10 16:41-18:01 incident: Eva arrives home, Companion App frozen at 16:11 not_home."""
        sim = HASimulator(start_time=datetime.datetime(2026, 12, 10, 13, 11, 57, tzinfo=datetime.timezone.utc))  # 16:11:57 MSK
        lat, lon = offset_latlon(380.4)
        sim.set_state("person.eva", "not_home", eval_automations=False)
        sim.set_state("device_tracker.eva", "not_home", {"latitude": lat, "longitude": lon, "gps_accuracy": 28.0}, eval_automations=False)
        sim.set_state("sensor.eva_wi_fi_connection", "<not connected>", eval_automations=False)
        sim.set_state("binary_sensor.door_lock_eva_away", "on", eval_automations=False)
        sim.set_state("input_boolean.door_lock_eva_armed", "on", eval_automations=False)

        # 16:41:33 Eva physically arrives home (BLE + exterior camera motion); phone NEVER sends GPS/Wi-Fi update!
        sim.advance_to(datetime.datetime(2026, 12, 10, 13, 41, 33, tzinfo=datetime.timezone.utc))
        sim.set_state("binary_sensor.kvartira_motion", "on")
        sim.set_state("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "7.9")
        self.assertEqual(len(sim.unlock_calls), 1)
        self.assertEqual(sim.store["input_boolean.door_lock_eva_armed"].state, "off")

        # 16:42:15 Camera turns off (normal 42s cooldown after entry)
        sim.advance_to(datetime.datetime(2026, 12, 10, 13, 42, 15, tzinfo=datetime.timezone.utc))
        sim.set_state("binary_sensor.kvartira_motion", "off")

        # 16:46:24..18:01:23 Eva walks repeatedly between far bedroom (BLE unknown > 5 min) and corridor (4.3m)
        for minute_drop, minute_back in [(46, 63), (65, 72), (82, 87), (105, 114), (118, 121)]:
            t_drop = datetime.datetime(2026, 12, 10, 13, 0, 0, tzinfo=datetime.timezone.utc) + datetime.timedelta(minutes=minute_drop)
            t_back = datetime.datetime(2026, 12, 10, 13, 0, 0, tzinfo=datetime.timezone.utc) + datetime.timedelta(minutes=minute_back)
            sim.set_state("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "unknown", ts=t_drop)
            sim.set_state("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "4.3", ts=t_back)

        # ZERO false arms and ZERO extra unlocks!
        self.assertEqual(sim.arm_events, [])
        self.assertEqual(len(sim.unlock_calls), 1)

    def test_18_zap_6am_gps_spoofing_with_wifi_off_blocked_by_exterior_gate(self):
        """Exact replay of 2026-12-06 06:46: Wi-Fi OFF + Moscow GPS spoofing 15km (acc=4m) while asleep."""
        sim = HASimulator(start_time=datetime.datetime(2026, 12, 6, 3, 40, 0, tzinfo=datetime.timezone.utc))
        # Zap arrived at 01:56 MSK, Wi-Fi turned off manually
        sim.set_state("input_datetime.door_lock_zap_last_arrival", "2026-12-06 01:56:24", eval_automations=False)
        sim.set_state("input_datetime.door_lock_last_exterior_activity", "2026-12-06 01:56:24", eval_automations=False)
        sim.set_state("binary_sensor.zapphone_wi_fi_state_2", "off", eval_automations=False)
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "<not connected>", eval_automations=False)

        # 06:46:09 Moscow REB teleports GPS 15km away with acc=4.0m (no exterior door motion!)
        lat, lon = offset_latlon(15071.0)
        sim.advance_to(datetime.datetime(2026, 12, 6, 3, 46, 9, tzinfo=datetime.timezone.utc))
        sim.set_state("person.zap", "not_home")
        sim.set_state("device_tracker.zapphone_2", "not_home", {"latitude": lat, "longitude": lon, "gps_accuracy": 4.0})
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=15))

        # MUST NOT arm because nobody ever exited the front door!
        self.assertEqual(sim.store["binary_sensor.door_lock_zap_away"].state, "off")
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "off")
        self.assertEqual(sim.arm_events, [])

    def test_19_quick_reexit_48s_after_arrival_arms_and_unlocks(self):
        """Exact replay of 2026-12-04 14:55:00 -> 14:55:48 quick re-exit -> 15:08:40 return."""
        sim = HASimulator(start_time=datetime.datetime(2026, 12, 4, 11, 54, 50, tzinfo=datetime.timezone.utc))
        sim.set_state("person.masy", "home", eval_automations=False)
        sim.set_state("device_tracker.masy_2", "home", eval_automations=False)
        sim.set_state("sensor.masy_wi_fi_connection_2", "<not connected>", eval_automations=False)
        sim.set_state("binary_sensor.door_lock_masy_away", "on", eval_automations=False)
        sim.set_state("input_boolean.door_lock_masy_armed", "on", eval_automations=False)

        # 14:55:00 Masy arrives
        sim.advance_to(datetime.datetime(2026, 12, 4, 11, 55, 0, tzinfo=datetime.timezone.utc))
        sim.set_state("binary_sensor.kvartira_motion", "on")
        sim.set_state("sensor.bermuda_8779e4cd780b454fba48c48a719d242c_100_40004_distance", "4.0")
        self.assertEqual(len(sim.unlock_calls), 1)
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "off")

        # 14:55:48 (+48s) Masy walks right back out -> person_occupancy -> on, motion stays on until 14:56:26
        sim.advance_to(datetime.datetime(2026, 12, 4, 11, 55, 48, tzinfo=datetime.timezone.utc))
        sim.set_state("binary_sensor.kvartira_person_occupancy", "on")
        sim.advance_to(datetime.datetime(2026, 12, 4, 11, 55, 52, tzinfo=datetime.timezone.utc))
        sim.set_state("binary_sensor.kvartira_person_occupancy", "off")
        sim.advance_to(datetime.datetime(2026, 12, 4, 11, 56, 20, tzinfo=datetime.timezone.utc))
        sim.set_state("sensor.bermuda_8779e4cd780b454fba48c48a719d242c_100_40004_distance", "unknown")
        sim.advance_to(datetime.datetime(2026, 12, 4, 11, 56, 26, tzinfo=datetime.timezone.utc))
        sim.set_state("binary_sensor.kvartira_motion", "off")

        # 14:58:25 (>2 min) -> MUST arm!
        sim.advance_to(datetime.datetime(2026, 12, 4, 11, 58, 25, tzinfo=datetime.timezone.utc))
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "on")

        # 15:08:40 returns (BLE 3s before motion!) -> MUST unlock cleanly!
        sim.advance_to(datetime.datetime(2026, 12, 4, 12, 8, 40, tzinfo=datetime.timezone.utc))
        sim.set_state("sensor.bermuda_8779e4cd780b454fba48c48a719d242c_100_40004_distance", "5.0")
        self.assertEqual(len(sim.unlock_calls), 1)  # waiting for exterior camera
        sim.advance_to(datetime.datetime(2026, 12, 4, 12, 8, 43, tzinfo=datetime.timezone.utc))
        sim.set_state("binary_sensor.kvartira_motion", "on")
        self.assertEqual(len(sim.unlock_calls), 2)

    def test_20_ble_before_camera_unlocks_instantly_on_kvartira_motion(self):
        """BLE detects person in elevator 3s before kvartira_motion -> zero deadlock, instant unlock on motion."""
        sim = HASimulator()
        sim.set_state("person.masy", "not_home")
        sim.set_state("device_tracker.masy_2", "not_home")
        sim.set_state("sensor.masy_wi_fi_connection_2", "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "on")
        # BLE hits first (elevator), camera still off -> does NOT unlock AND does NOT disarm!
        sim.set_state("sensor.bermuda_8779e4cd780b454fba48c48a719d242c_100_40004_distance", "6.0")
        self.assertEqual(len(sim.unlock_calls), 0)
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "on")
        # 3s later steps onto landing -> kvartira_motion -> on -> INSTANT UNLOCK!
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=3))
        sim.set_state("binary_sensor.kvartira_motion", "on")
        self.assertEqual(len(sim.unlock_calls), 1)
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "off")

    def test_21_camera_offline_fails_open_while_stale_guard_stays_active(self):
        """If Frigate camera goes unavailable, real arrival still unlocks (fail-open), stale tracker still blocked!"""
        sim = HASimulator()
        sim.set_state("binary_sensor.kvartira_motion", "unavailable")
        sim.set_state("person.zap", "not_home")
        sim.set_state("device_tracker.zapphone_2", "not_home")
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "on")
        # Returns with camera still unavailable -> fail-open unlocks!
        sim.set_state("sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", "4.0")
        self.assertEqual(len(sim.unlock_calls), 1)
        # Now phone tracker is stale (older than last_arrival) -> walking to bedroom MUST NOT re-arm!
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=2))
        sim.set_state("sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", "unknown")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=5))
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "off")

    def test_22_ha_restart_while_away_preserves_armed_and_while_home_blocks_stale(self):
        """HA restart at 13:00 preserves armed away member (school/work) AND blocks home stale member."""
        sim = HASimulator(start_time=datetime.datetime(2026, 12, 10, 10, 0, 0, tzinfo=datetime.timezone.utc))  # 13:00 MSK
        # Simulate HA boot: masy is at work (armed=on since 07:56, last_ext=07:45 = 5h ago!)
        sim.set_state("input_boolean.door_lock_masy_armed", "on", eval_automations=False)
        sim.set_state("input_datetime.door_lock_masy_last_arrival", "2026-12-09 18:58:14", eval_automations=False)
        sim.set_state("input_datetime.door_lock_last_exterior_activity", "2026-12-10 07:45:00", eval_automations=False)
        sim.set_state("person.masy", "not_home", eval_automations=False)
        sim.set_state("device_tracker.masy_2", "not_home", eval_automations=False)
        sim.set_state("sensor.masy_wi_fi_connection_2", "<not connected>", eval_automations=False)
        sim.set_state("binary_sensor.door_lock_masy_away", "unknown", eval_automations=False)
        # Meanwhile eva is home (armed=off, arrived 12:00) with stale not_home restored at boot
        sim.set_state("input_boolean.door_lock_eva_armed", "off", eval_automations=False)
        sim.set_state("input_datetime.door_lock_eva_last_arrival", "2026-12-10 12:00:00", eval_automations=False)
        sim.set_state("person.eva", "not_home", eval_automations=False)
        sim.set_state("device_tracker.eva", "not_home", eval_automations=False)
        sim.set_state("sensor.eva_wi_fi_connection", "<not connected>", eval_automations=False)

        sim._recompute_templates()
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=20))
        # Masy MUST stay away=on & armed=on! Eva MUST stay away=off & armed=off!
        self.assertEqual(sim.store["binary_sensor.door_lock_masy_away"].state, "on")
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "on")
        self.assertEqual(sim.store["binary_sensor.door_lock_eva_away"].state, "off")
        self.assertEqual(sim.store["input_boolean.door_lock_eva_armed"].state, "off")

    def test_23_real_6day_home_assistant_replay(self):
        """Replay ALL 6 days of real HA sensor history (2026-12-04 10:00 -> 2026-12-10 18:03 MSK, 71 MB)."""
        if not SCRATCH_SIM_6D_DIR.exists():
            self.skipTest("6-day scratch history files not present")
        chunks = sorted(SCRATCH_SIM_6D_DIR.glob("chunk_*.json"))
        if not chunks:
            self.skipTest("6-day chunks not present")

        # Input entities only (exclude derived entities so simulator computes v2.1.0 from scratch!)
        input_eids = {
            "person.zap", "person.masy", "person.eva",
            "device_tracker.zapphone_2", "device_tracker.masy_2", "device_tracker.eva",
            "sensor.zapphone_wi_fi_connection_2", "sensor.masy_wi_fi_connection_2", "sensor.eva_wi_fi_connection",
            "binary_sensor.zapphone_wi_fi_state_2", "binary_sensor.masy_wi_fi_state_2", "binary_sensor.eva_wi_fi_state",
            "sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance",
            "sensor.bermuda_8779e4cd780b454fba48c48a719d242c_100_40004_distance",
            "sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance",
            "binary_sensor.kvartira_motion",
            "binary_sensor.kvartira_person_occupancy",
            "binary_sensor.delivery_zone_person_occupancy",
        }
        start_replay = datetime.datetime(2026, 12, 4, 7, 0, 0, tzinfo=datetime.timezone.utc)
        all_pts = []
        seen = set()
        for cp in chunks:
            for series in json.loads(cp.read_text(encoding="utf-8")):
                if not series:
                    continue
                eid = series[0]["entity_id"]
                if eid not in input_eids:
                    continue
                for pt in series:
                    ts_str = pt.get("last_updated") or pt["last_changed"]
                    ts = datetime.datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                    if ts < start_replay:
                        continue
                    key = (ts, eid, pt["state"])
                    if key in seen:
                        continue
                    seen.add(key)
                    all_pts.append((ts, eid, pt["state"], pt.get("attributes", {})))

        all_pts.sort(key=lambda x: x[0])
        sim = HASimulator(start_time=start_replay)
        # Initial state on 2026-12-04 10:00 MSK: all 3 home
        sim.set_state("input_number.door_lock_home_gps_radius_m", "22.0", eval_automations=False)
        sim.set_state("input_datetime.door_lock_zap_last_arrival", "2026-12-04 08:32:00", eval_automations=False)
        sim.set_state("input_datetime.door_lock_masy_last_arrival", "2026-12-04 08:32:46", eval_automations=False)
        sim.set_state("input_datetime.door_lock_eva_last_arrival", "2026-12-04 08:32:46", eval_automations=False)
        sim.set_state("input_datetime.door_lock_last_exterior_activity", "2026-12-04 08:32:50", eval_automations=False)

        for ts, eid, st, attrs in all_pts:
            sim.set_state(eid, st, attrs, ts=ts, eval_automations=True)

        print("\n=== 6-DAY REAL REPLAY ARM EVENTS ===")
        for ts, m in sim.arm_events:
            print(f"  ARM:    {ts.astimezone(MSK).strftime('%m-%d %H:%M:%S')} | {m}")
        print("=== 6-DAY REAL REPLAY AUTO-UNLOCK EVENTS ===")
        for ts, m in sim.unlock_calls:
            print(f"  UNLOCK: {ts.astimezone(MSK).strftime('%m-%d %H:%M:%S')} | {m}")

        # 1. ZERO false unlocks on 2026-12-10 after 16:42 (the 5 eva indoor unlocks 17:03..18:01 MUST BE GONE!)
        dec10_late = [
            (ts.astimezone(MSK).strftime("%H:%M:%S"), m)
            for ts, m in sim.unlock_calls
            if ts >= datetime.datetime(2026, 12, 10, 13, 45, 0, tzinfo=datetime.timezone.utc)
        ]
        self.assertEqual(dec10_late, [], f"False indoor unlocks on Dec 10 evening: {dec10_late}")

        # 2. ZERO false arms for eva on Dec 10 evening
        eva_late_arms = [
            ts.astimezone(MSK).strftime("%H:%M:%S")
            for ts, m in sim.arm_events
            if m == "eva" and ts >= datetime.datetime(2026, 12, 10, 13, 45, 0, tzinfo=datetime.timezone.utc)
        ]
        self.assertEqual(eva_late_arms, [], f"False eva arms on Dec 10 evening: {eva_late_arms}")

        # 3. ZERO false morning/daytime arms for zap (Dec 6 06:48, Dec 8 06:11, Dec 9 06:44/10:57/12:42)!
        zap_false_arms = [
            ts.astimezone(MSK).strftime("%m-%d %H:%M")
            for ts, m in sim.arm_events
            if m == "zap" and (
                (ts.astimezone(MSK).date() == datetime.date(2026, 12, 6) and ts.astimezone(MSK).hour < 12)
                or (ts.astimezone(MSK).date() == datetime.date(2026, 12, 8) and ts.astimezone(MSK).hour < 12)
                or (ts.astimezone(MSK).date() == datetime.date(2026, 12, 9) and ts.astimezone(MSK).hour < 15)
            )
        ]
        self.assertEqual(zap_false_arms, [], f"False zap GPS-spoof/drift arms: {zap_false_arms}")

        # 4. ALL real arrivals across 6 days MUST unlock (expect 16 distinct arrival episodes, including 12-10 16:41 eva!)
        self.assertGreaterEqual(len(sim.unlock_calls), 16, f"Missed real arrivals! Got {len(sim.unlock_calls)}")

    def test_24_neighbor_motion_after_bedroom_drop_never_arms_or_unlocks(self):
        """Exact replay of Dec 10 16:46:24 bedroom BLE drop + 16:48:31 neighbor motion + 17:13 neighbor motion."""
        sim = HASimulator(start_time=datetime.datetime(2026, 12, 10, 13, 11, 57, tzinfo=datetime.timezone.utc))
        lat, lon = offset_latlon(380.4)
        sim.set_state("person.eva", "not_home", eval_automations=False)
        sim.set_state("device_tracker.eva", "not_home", {"latitude": lat, "longitude": lon, "gps_accuracy": 28.0}, eval_automations=False)
        sim.set_state("sensor.eva_wi_fi_connection", "<not connected>", eval_automations=False)
        sim.set_state("binary_sensor.door_lock_eva_away", "on", eval_automations=False)
        sim.set_state("input_boolean.door_lock_eva_armed", "on", eval_automations=False)
        # 16:41:33 Eva arrives home
        sim.set_state("binary_sensor.kvartira_motion", "on", ts=datetime.datetime(2026, 12, 10, 13, 41, 33, tzinfo=datetime.timezone.utc))
        sim.set_state("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "7.9")
        self.assertEqual(len(sim.unlock_calls), 1)
        sim.set_state("binary_sensor.kvartira_motion", "off", ts=datetime.datetime(2026, 12, 10, 13, 42, 15, tzinfo=datetime.timezone.utc))
        # 16:46:24 Eva walks into far bedroom (BLE -> unknown)
        sim.set_state("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "unknown", ts=datetime.datetime(2026, 12, 10, 13, 46, 24, tzinfo=datetime.timezone.utc))
        # 16:48:31 (+127s later!) neighbor walks past outside -> MUST NOT arm Eva!
        sim.set_state("binary_sensor.kvartira_motion", "on", ts=datetime.datetime(2026, 12, 10, 13, 48, 31, tzinfo=datetime.timezone.utc))
        sim.set_state("binary_sensor.kvartira_motion", "off", ts=datetime.datetime(2026, 12, 10, 13, 49, 11, tzinfo=datetime.timezone.utc))
        sim.advance_to(datetime.datetime(2026, 12, 10, 13, 55, 0, tzinfo=datetime.timezone.utc))
        self.assertEqual(sim.store["input_boolean.door_lock_eva_armed"].state, "off")
        # Even if Eva were somehow armed while already sitting at 5m for 50s, a neighbor at +50s MUST NOT unlock!
        sim.set_state("input_boolean.door_lock_eva_armed", "on", eval_automations=False)
        sim.set_state("sensor.bermuda_4fcfd8f4b17d4f89a7eaedbc7cbb23a2_100_40004_distance", "5.0", ts=datetime.datetime(2026, 12, 10, 14, 12, 7, tzinfo=datetime.timezone.utc))
        self.assertEqual(len(sim.unlock_calls), 1)
        sim.set_state("binary_sensor.kvartira_motion", "on", ts=datetime.datetime(2026, 12, 10, 14, 13, 0, tzinfo=datetime.timezone.utc))
        self.assertEqual(len(sim.unlock_calls), 1)

    def test_25_locking_or_cooldown_never_disarms_and_locks_out_resident(self):
        """Adversarial CRITICAL #1: arriving while lock is 'locking' MUST NOT disarm resident without unlocking."""
        sim = HASimulator()
        sim.set_state("person.zap", "not_home")
        sim.set_state("device_tracker.zapphone_2", "not_home")
        sim.set_state("sensor.zapphone_wi_fi_connection_2", "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "on")
        # Someone inside started locking the door right as zap arrives
        sim.set_state("lock.sherlock_m1", "locking", eval_automations=False)
        sim.set_state("binary_sensor.kvartira_motion", "on")
        sim.set_state("sensor.bermuda_00bc3694fdca41ce9d22487a4d6aa93c_100_40004_distance", "4.0")
        self.assertEqual(len(sim.unlock_calls), 0)
        # Zap MUST STILL BE ARMED (not locked outside!)
        self.assertEqual(sim.store["input_boolean.door_lock_zap_armed"].state, "on")

    def test_26_lobby_pause_30s_before_person_occupancy_still_unlocks(self):
        """Adversarial CRITICAL #2: pausing 30s in lobby at <=8m before stepping in front of camera still unlocks."""
        sim = HASimulator()
        sim.set_state("person.masy", "not_home")
        sim.set_state("device_tracker.masy_2", "not_home")
        sim.set_state("sensor.masy_wi_fi_connection_2", "<not connected>")
        sim.advance_to(sim.now_dt + datetime.timedelta(minutes=3))
        sim.set_state("sensor.bermuda_8779e4cd780b454fba48c48a719d242c_100_40004_distance", "6.0")
        self.assertEqual(len(sim.unlock_calls), 0)
        # Pauses 30s in elevator/lobby, then steps onto landing -> MUST unlock!
        sim.advance_to(sim.now_dt + datetime.timedelta(seconds=30))
        sim.set_state("binary_sensor.kvartira_motion", "on")
        self.assertEqual(len(sim.unlock_calls), 1)
        self.assertEqual(sim.store["input_boolean.door_lock_masy_armed"].state, "off")


if __name__ == "__main__":
    unittest.main(verbosity=2)
