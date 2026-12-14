"""HMI for the robotic arm production line (Tkinter) + InfluxDB writer."""
import threading
import tkinter as tk
from tkinter import ttk

from arm_backend import PARTS, PM_INTERVAL_TICKS, SUBS, TEMP_RESET, ArmLine, State

try:
    import requests
except ImportError:  # CMMS reporting is optional
    requests = None

try:
    from influxdb_client import InfluxDBClient, Point
    from influxdb_client.client.write_api import SYNCHRONOUS
except ImportError:  # HMI still works without the database
    InfluxDBClient = None

URL, TOKEN, ORG, BUCKET = "http://localhost:8086", "my-super-secret-token", "lecture", "factory"
TICK_MS = 500
CMMS_URL = "http://localhost:5000/api/downtime"
COLORS = {State.PRODUCTIVE: "#2e9e4f", State.STANDBY: "#e0a800",
          State.DOWNTIME: "#d63232", State.SCHEDULED: "#2f6fd6"}


def post_to_cmms(event):
    """Send a downtime event to the CMMS web app (never blocks the HMI)."""
    if requests is None:
        return

    def run():
        try:
            requests.post(CMMS_URL, json=event, timeout=2)
        except Exception as exc:  # noqa: BLE001
            print("CMMS not reachable:", exc)

    threading.Thread(target=run, daemon=True).start()


class InfluxWriter:
    def __init__(self):
        self.ok = False
        self.api = None
        if InfluxDBClient is None:
            return
        try:
            self.client = InfluxDBClient(url=URL, token=TOKEN, org=ORG, timeout=2000)
            self.api = self.client.write_api(write_options=SYNCHRONOUS)
            self.ok = True
        except Exception as exc:  # noqa: BLE001
            print("InfluxDB not available:", exc)

    def write(self, points):
        if self.api is None:
            return
        try:
            self.api.write(bucket=BUCKET, org=ORG, record=points)
            self.ok = True
        except Exception as exc:  # noqa: BLE001
            print("InfluxDB write failed:", exc)
            self.ok = False


class App:
    def __init__(self, root):
        self.root = root
        self.line = ArmLine()
        self.db = InfluxWriter()
        self.logged = 0
        root.title("Robotic Arm Production Line")

        top = tk.Frame(root, padx=10, pady=10)
        top.pack(fill="x")
        self.state_lbl = tk.Label(top, text="", width=24, font=("Arial", 16, "bold"), fg="white")
        self.state_lbl.pack(side="left")
        self.fault_lbl = tk.Label(top, text="", font=("Arial", 12, "bold"), fg="#d63232")
        self.fault_lbl.pack(side="left", padx=15)

        btns = tk.Frame(root, padx=10)
        btns.pack(fill="x")
        tk.Button(btns, text="START", width=10, command=self.line.start).pack(side="left", padx=3)
        tk.Button(btns, text="STOP", width=10, command=self.line.stop).pack(side="left", padx=3)
        tk.Button(btns, text="RESET", width=10, command=self.on_reset).pack(side="left", padx=3)
        self.db_lbl = tk.Label(btns, text="")
        self.db_lbl.pack(side="right")

        info = tk.Frame(root, padx=10, pady=8)
        info.pack(fill="x")
        self.temp_lbl = tk.Label(info, font=("Arial", 12))
        self.temp_lbl.pack(side="left")
        self.count_lbl = tk.Label(info, font=("Arial", 12))
        self.count_lbl.pack(side="right")
        self.pm_lbl = tk.Label(root, font=("Arial", 11), fg="#2f6fd6", anchor="w", padx=10)
        self.pm_lbl.pack(fill="x")

        self.tree = ttk.Treeview(root, columns=("bin", "made", "rej"), height=len(PARTS) + len(SUBS))
        self.tree.heading("#0", text="Part / sub-assembly")
        self.tree.heading("bin", text="In bin")
        self.tree.heading("made", text="Made")
        self.tree.heading("rej", text="Rejected")
        for c in ("bin", "made", "rej"):
            self.tree.column(c, width=80, anchor="center")
        self.tree.pack(fill="x", padx=10)
        for name in list(PARTS) + list(SUBS):
            self.tree.insert("", "end", iid=name, text=name)

        tk.Label(root, text="Defect log (stage - item - reason)", anchor="w").pack(fill="x", padx=10, pady=(8, 0))
        self.log = tk.Listbox(root, height=8)
        self.log.pack(fill="x", padx=10, pady=(0, 10))

        self.refresh()
        root.after(TICK_MS, self.loop)

    def on_reset(self):
        if self.line.state == State.DOWNTIME:
            if self.line.servo_temp > TEMP_RESET:
                return
            self.line.reset_fault()
        else:
            self.line.reset()
            self.logged = 0
            self.sent = 0
            self.log.delete(0, "end")

    def loop(self):
        self.line.step()
        while self.line.events:
            ev = self.line.events.pop(0)
            ev["duration_s"] = ev.pop("duration_ticks") * TICK_MS // 1000
            post_to_cmms(ev)
        self.refresh()
        self.send_to_db()
        self.root.after(TICK_MS, self.loop)

    def refresh(self):
        ln = self.line
        self.state_lbl.config(text=ln.state.value.upper(), bg=COLORS[ln.state])
        if ln.fault:
            hot = ln.servo_temp > TEMP_RESET
            self.fault_lbl.config(text="FAULT: %s%s" % (ln.fault, "  (cooling down...)" if hot else "  - press RESET"))
        elif ln.state == State.SCHEDULED:
            self.fault_lbl.config(text="Scheduled maintenance: inspecting equipment (%d s left)"
                                  % (ln.pm_left * TICK_MS // 1000), fg="#2f6fd6")
        else:
            self.fault_lbl.config(text="")
        if ln.fault:
            self.fault_lbl.config(fg="#d63232")
        left = (PM_INTERVAL_TICKS - ln.run_ticks) * TICK_MS // 1000
        self.pm_lbl.config(text="Next scheduled inspection (every 2 weeks, shown as 2.5 min): in %d s of run time" % left
                           if ln.state != State.SCHEDULED else "Planned inspection in progress")
        self.temp_lbl.config(text="Assembly servo temperature: %.1f C" % ln.temp_sensor)
        self.count_lbl.config(text="Shipped: %d   Rejected: %d" % (ln.arms_shipped, ln.arms_rejected))
        self.db_lbl.config(text="InfluxDB: connected" if self.db.ok else "InfluxDB: offline",
                           fg="#2e9e4f" if self.db.ok else "#d63232")
        for name in list(PARTS) + list(SUBS):
            self.tree.item(name, values=(len(ln.bins[name]), ln.produced[name], ln.rejected[name]))
        for d in ln.defects[self.logged:]:
            self.log.insert(0, "t=%d  %s - %s - %s" % (d.tick, d.stage, d.item, d.reason))
        self.logged = len(ln.defects)

    def send_to_db(self):
        ln = self.line
        if InfluxDBClient is None:
            return
        points = [Point("machine").tag("line", "A")
                  .field("temperature", float(ln.temp_sensor))
                  .field("parts_total", ln.arms_shipped)
                  .field("rejected_total", ln.arms_rejected)
                  .field("state", ln.state.value)]
        for d in ln.defects[self.sent:]:
            points.append(Point("defect").tag("line", "A").tag("stage", d.stage)
                          .tag("item", d.item).tag("reason", d.reason).field("count", 1))
        self.sent = len(ln.defects)
        self.db.write(points)

    sent = 0


if __name__ == "__main__":
    window = tk.Tk()
    App(window)
    window.mainloop()
