"""Backend for the 3-DOF robotic arm production line (no GUI, no database)."""
import random
from collections import deque
from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum


class State(Enum):
    STANDBY = "Standby"
    PRODUCTIVE = "Productive"
    DOWNTIME = "Unscheduled Downtime"
    SCHEDULED = "Scheduled Downtime"


# name: (parts per arm, defect rate, [reasons])
PARTS = {
    "base_plate":        (1, 0.02, ["Warped, does not sit flat"]),
    "turntable_bracket": (1, 0.03, ["Mounting holes misaligned"]),
    "shoulder_bracket":  (1, 0.03, ["Bent U-shape"]),
    "servo":             (4, 0.06, ["Jitters under load", "Does not reach full range"]),
    "servo_horn":        (4, 0.02, ["Stripped teeth"]),
    "link1":             (1, 0.04, ["Bent", "Wrong length"]),
    "link2":             (1, 0.04, ["Bent", "Wrong length"]),
    "gripper_body":      (1, 0.02, ["Cracked frame"]),
    "gripper_finger":    (2, 0.05, ["Fingers do not close evenly"]),
    "pivot_pin":         (2, 0.04, ["Loose fit"]),
    "controller_board":  (1, 0.05, ["Firmware flash failed"]),
    "power_connector":   (1, 0.02, ["No power output"]),
    "wiring_harness":    (1, 0.04, ["Loose wire connection"]),
    "screw_kit":         (1, 0.01, ["Wrong screw size in kit"]),
}

# sub-assembly: ({part or sub-assembly: count}, defect rate, [reasons])
SUBS = {
    "base_joint":      ({"servo": 1, "servo_horn": 1, "turntable_bracket": 1}, 0.03, ["Range-of-motion test failed"]),
    "shoulder_joint":  ({"servo": 1, "servo_horn": 1, "shoulder_bracket": 1}, 0.03, ["Range-of-motion test failed"]),
    "elbow_joint":     ({"servo": 1, "servo_horn": 1}, 0.03, ["Range-of-motion test failed"]),
    "gripper":         ({"servo": 1, "servo_horn": 1, "gripper_body": 1, "gripper_finger": 2, "pivot_pin": 2}, 0.03, ["Open/close test failed"]),
    "controller_unit": ({"controller_board": 1, "power_connector": 1}, 0.02, ["Self-test failed"]),
    "arm_structure":   ({"base_plate": 1, "link1": 1, "link2": 1}, 0.02, ["Structure not straight"]),
}
FINAL = {"base_joint": 1, "shoulder_joint": 1, "elbow_joint": 1, "gripper": 1,
         "controller_unit": 1, "arm_structure": 1, "wiring_harness": 1, "screw_kit": 1}
FINAL_RATE = 0.04
FINAL_REASON = "Position error above tolerance"

BIN_LIMIT = 12
TEMP_AMBIENT, TEMP_FAULT, TEMP_RESET = 25.0, 70.0, 45.0

# Thermal model of the assembly robot servo (first-order heating / cooling):
#   dT = HEAT_POWER * load - COOL_K * fan_eff * (T - ambient)       (per tick)
# load     : random per work cycle (batch weight, stiff joint ...)
# fan_eff  : cooling fan efficiency, drops with run time since the last service
HEAT_POWER = 0.30
COOL_K = 0.004
LOAD_RANGE = (0.6, 1.5)
FAN_WEAR_PER_TICK = 0.0012
FAN_MIN_EFF = 0.5
IDLE_COOL_K = 0.02          # cooling when the servo is not working
PM_COOL_K = 0.08            # cooling during the planned inspection (fan serviced)
SENSOR_NOISE = 0.15         # temperature sensor noise (deg C)
PM_ENABLED = True           # set False to compare "no preventive maintenance"
FAULT_NAME = "Assembly servo overheat"

# Preventive maintenance: every 2 weeks of "factory time".
# Demo time compression: 300 productive ticks (2.5 min) = 14 days.
PM_INTERVAL_TICKS = 300
PM_DURATION_TICKS = 40
PM_INTERVAL_DAYS = 14


@dataclass
class DefectEvent:
    tick: int
    stage: str
    item: str
    reason: str


class ArmLine:
    def __init__(self, seed=None):
        self.rng = random.Random(seed)
        self.reset()

    def reset(self):
        self.state = State.STANDBY
        self.tick_no = 0
        self.fault = ""
        self.servo_temp = TEMP_AMBIENT
        self.temp_sensor = TEMP_AMBIENT
        self.load = self._new_load()
        self.run_ticks = 0          # productive ticks since last inspection
        self.pm_left = 0
        self.pm_count = 0
        self.base_date = date.today()
        self.events = []            # downtime events for the CMMS (HMI sends them)
        self.bins = {n: deque() for n in list(PARTS) + list(SUBS)}
        self.final_bin = 0
        self.produced = {n: 0 for n in list(PARTS) + list(SUBS)}
        self.rejected = {n: 0 for n in list(PARTS) + list(SUBS)}
        self.arms_built = 0
        self.arms_shipped = 0
        self.arms_rejected = 0
        self.defects = []

    # ---- controls ----
    def start(self):
        if self.state == State.STANDBY:
            self.load = self._new_load()
            self.state = State.PRODUCTIVE

    def stop(self):
        if self.state == State.PRODUCTIVE:
            self.state = State.STANDBY

    def reset_fault(self):
        if self.state == State.DOWNTIME and self.servo_temp <= TEMP_RESET:
            self.fault = ""
            self.load = self._new_load()
            self.state = State.STANDBY

    # ---- helpers ----
    def _new_load(self):
        return self.rng.uniform(*LOAD_RANGE)

    def fan_eff(self):
        return max(FAN_MIN_EFF, 1.0 - FAN_WEAR_PER_TICK * self.run_ticks)

    def _read_sensor(self):
        self.temp_sensor = self.servo_temp + self.rng.gauss(0, SENSOR_NOISE)

    def _sim_date(self, days):
        return (self.base_date + timedelta(days=days)).isoformat()

    def _inspect(self, stage, name, rate, reasons):
        """Return True if good. Otherwise log the defect with its reason."""
        if self.rng.random() < rate:
            reason = self.rng.choice(reasons)
            self.defects.append(DefectEvent(self.tick_no, stage, name, reason))
            return False
        return True

    def _take(self, recipe):
        if all(len(self.bins[k]) >= v for k, v in recipe.items()):
            for k, v in recipe.items():
                for _ in range(v):
                    self.bins[k].popleft()
            return True
        return False

    # ---- one simulation step ----
    def step(self):
        self.tick_no += 1
        if self.state == State.PRODUCTIVE:
            heat = HEAT_POWER * self.load
            cool = COOL_K * self.fan_eff() * (self.servo_temp - TEMP_AMBIENT)
            self.servo_temp += heat - cool
            self._read_sensor()
            if self.servo_temp >= TEMP_FAULT:
                self.state = State.DOWNTIME
                self.fault = FAULT_NAME
                self.defects.append(DefectEvent(self.tick_no, "machine", "assembly_servo", FAULT_NAME))
                days = self.pm_count * PM_INTERVAL_DAYS + int(PM_INTERVAL_DAYS * self.run_ticks / PM_INTERVAL_TICKS)
                self.events.append({"kind": "unscheduled", "sim_date": self._sim_date(days),
                                    "note": FAULT_NAME, "duration_ticks": 0})
                return
            self.run_ticks += 1
            if PM_ENABLED and self.run_ticks >= PM_INTERVAL_TICKS:
                self.state = State.SCHEDULED
                self.pm_left = PM_DURATION_TICKS
                return
            self._run_production()
        elif self.state == State.SCHEDULED:
            # planned inspection: fans cleaned, servo cools quickly
            self.servo_temp -= PM_COOL_K * (self.servo_temp - TEMP_AMBIENT)
            self._read_sensor()
            self.pm_left -= 1
            if self.pm_left <= 0:
                self.pm_count += 1
                self.run_ticks = 0
                self.events.append({"kind": "scheduled",
                                    "sim_date": self._sim_date(self.pm_count * PM_INTERVAL_DAYS),
                                    "note": "Biweekly equipment inspection",
                                    "duration_ticks": PM_DURATION_TICKS})
                self.load = self._new_load()
                self.state = State.PRODUCTIVE
        else:
            self.servo_temp -= IDLE_COOL_K * (self.servo_temp - TEMP_AMBIENT)
            self._read_sensor()

    def _run_production(self):
        # 1) component makers + component QC
        for name, (qty, rate, reasons) in PARTS.items():
            for _ in range(qty):
                if len(self.bins[name]) >= BIN_LIMIT:
                    break
                self.produced[name] += 1
                if self._inspect("component QC", name, rate, reasons):
                    self.bins[name].append(name)
                else:
                    self.rejected[name] += 1
        # 2) sub-assemblies + sub-assembly test
        for name, (recipe, rate, reasons) in SUBS.items():
            if len(self.bins[name]) < BIN_LIMIT and self._take(recipe):
                self.produced[name] += 1
                if self._inspect("sub-assembly test", name, rate, reasons):
                    self.bins[name].append(name)
                else:
                    self.rejected[name] += 1
        # 3) final assembly + calibration test + packaging
        if self._take(FINAL):
            self.arms_built += 1
            if self._inspect("final QC", "robot_arm", FINAL_RATE, [FINAL_REASON]):
                self.arms_shipped += 1
            else:
                self.arms_rejected += 1

    def snapshot(self):
        return {
            "state": self.state.value,
            "fault": self.fault,
            "servo_temp": round(self.temp_sensor, 1),
            "arms_built": self.arms_built,
            "arms_shipped": self.arms_shipped,
            "arms_rejected": self.arms_rejected,
        }


if __name__ == "__main__":
    line = ArmLine(seed=1)
    line.start()
    for _ in range(300):
        line.step()
        if line.state == State.DOWNTIME:
            print("FAULT:", line.fault, "at tick", line.tick_no)
            break
    print(line.snapshot())
    for d in line.defects[-5:]:
        print(d)
