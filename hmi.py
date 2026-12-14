"""HMI for the robotic arm production line (Tkinter) + InfluxDB writer + CMMS reporting."""
import threading
import tkinter as tk
from tkinter import ttk

from arm_backend import (PARTS, PM_INTERVAL_TICKS, SUBS, TEMP_AMBIENT, TEMP_FAULT,
                         TEMP_RESET, ArmLine, State)

try:
    from influxdb_client import InfluxDBClient, Point
    from influxdb_client.client.write_api import SYNCHRONOUS
except ImportError:  # HMI still works without the database
    InfluxDBClient = None

try:
    import requests
except ImportError:  # CMMS reporting is optional
    requests = None

URL, TOKEN, ORG, BUCKET = "http://localhost:8086", "my-super-secret-token", "lecture", "factory"
CMMS_URL = "http://localhost:5000/api/downtime"
TICK_MS = 500

# ---- look & feel -------------------------------------------------------------
BG, PANEL, PANEL2 = "#10151c", "#19212b", "#222c38"
TEXT, MUTED = "#e6edf3", "#8b98a5"
GREEN, YELLOW, RED, BLUE = "#2ea043", "#d29922", "#da3633", "#388bfd"
STATE_COLORS = {State.PRODUCTIVE: GREEN, State.STANDBY: YELLOW,
                State.DOWNTIME: RED, State.SCHEDULED: BLUE}
FONT = "Segoe UI"

cmms_status = {"ok": None}  # None = not tried yet


def post_to_cmms(event):
    """Send a downtime event to the CMMS web app (never blocks the HMI)."""
    if requests is None:
        return

    def run():
        try:
            requests.post(CMMS_URL, json=event, timeout=2)
            cmms_status["ok"] = True
        except Exception as exc:  # noqa: BLE001
            cmms_status["ok"] = False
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
    sent = 0

    def __init__(self, root):
        self.root = root
        self.line = ArmLine()
        self.db = InfluxWriter()
        self.logged = 0
        root.title("Robotic Arm Production Line - HMI")
        root.configure(bg=BG)
        root.minsize(1100, 760)
        self.style_widgets()
        self.build_header()
        self.build_controls()
        self.build_kpis()
        self.build_flow()
        self.build_tabs()
        self.refresh()
        root.after(TICK_MS, self.loop)

    # ---- construction ----------------------------------------------------------
    def style_widgets(self):
        st = ttk.Style()
        st.theme_use("clam")
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                     rowheight=24, borderwidth=0, font=(FONT, 10),
                     bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL)
        st.configure("Treeview.Heading", background=PANEL2, foreground=MUTED, borderwidth=0,
                     font=(FONT, 10, "bold"))
        st.map("Treeview", background=[("selected", PANEL2)])
        st.configure("TNotebook", background=BG, borderwidth=0, bordercolor=BG,
                     lightcolor=BG, darkcolor=BG, tabmargins=(0, 0, 0, 0))
        st.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(16, 6),
                     font=(FONT, 10, "bold"), borderwidth=0, focuscolor=PANEL2,
                     bordercolor=BG, lightcolor=PANEL, darkcolor=PANEL)
        st.map("TNotebook.Tab", background=[("selected", PANEL2)], foreground=[("selected", TEXT)])

    def build_header(self):
        head = tk.Frame(self.root, bg=BG)
        head.pack(fill="x", padx=18, pady=(14, 6))
        left = tk.Frame(head, bg=BG)
        left.pack(side="left")
        tk.Label(left, text="ROBOTIC ARM PRODUCTION LINE", bg=BG, fg=TEXT,
                 font=(FONT, 18, "bold")).pack(anchor="w")
        tk.Label(left, text="3-DOF robotic arm  |  Line A  |  Operator panel", bg=BG, fg=MUTED,
                 font=(FONT, 10)).pack(anchor="w")
        right = tk.Frame(head, bg=BG)
        right.pack(side="right")
        self.db_lbl = tk.Label(right, bg=BG, font=(FONT, 10, "bold"))
        self.db_lbl.pack(anchor="e")
        self.cmms_lbl = tk.Label(right, bg=BG, font=(FONT, 10, "bold"))
        self.cmms_lbl.pack(anchor="e")

    def build_controls(self):
        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=18, pady=6)
        self.banner = tk.Frame(bar, bg=GREEN, padx=18, pady=10)
        self.banner.pack(side="left", fill="x", expand=True)
        self.state_lbl = tk.Label(self.banner, bg=GREEN, fg="white", font=(FONT, 22, "bold"), anchor="w")
        self.state_lbl.pack(fill="x")
        self.msg_lbl = tk.Label(self.banner, bg=GREEN, fg="white", font=(FONT, 11), anchor="w")
        self.msg_lbl.pack(fill="x")
        btns = tk.Frame(bar, bg=BG)
        btns.pack(side="right", padx=(16, 0))
        for text, color, cmd in (("START", GREEN, self.on_start), ("STOP", YELLOW, self.on_stop),
                                 ("RESET", RED, self.on_reset)):
            tk.Button(btns, text=text, command=cmd, width=9, bg=color, fg="white",
                      activebackground=color, activeforeground="white", relief="flat",
                      font=(FONT, 12, "bold"), pady=12, cursor="hand2").pack(side="left", padx=4)

    def card(self, parent, title):
        frame = tk.Frame(parent, bg=PANEL, padx=14, pady=10)
        tk.Label(frame, text=title.upper(), bg=PANEL, fg=MUTED, font=(FONT, 9, "bold")).pack(anchor="w")
        return frame

    def build_kpis(self):
        row = tk.Frame(self.root, bg=BG)
        row.pack(fill="x", padx=18, pady=6)
        self.kpi = {}
        for key, title in (("shipped", "Arms shipped"), ("rejected", "Rejected at final QC"),
                           ("defects", "Defects (all stages)"), ("yield", "Final QC yield")):
            c = self.card(row, title)
            c.pack(side="left", fill="x", expand=True, padx=(0, 8))
            lbl = tk.Label(c, bg=PANEL, fg=TEXT, font=(FONT, 26, "bold"))
            lbl.pack(anchor="w")
            self.kpi[key] = lbl
        c = self.card(row, "Assembly servo temperature")
        c.pack(side="left", fill="x", expand=True)
        self.temp_lbl = tk.Label(c, bg=PANEL, fg=TEXT, font=(FONT, 26, "bold"))
        self.temp_lbl.pack(anchor="w")
        self.temp_bar = tk.Canvas(c, width=250, height=16, bg=PANEL2, highlightthickness=0)
        self.temp_bar.pack(anchor="w", pady=(2, 0))

    def build_flow(self):
        wrap = self.card(self.root, "Process flow")
        wrap.pack(fill="x", padx=18, pady=6)
        self.flow = tk.Canvas(wrap, height=104, bg=PANEL, highlightthickness=0)
        self.flow.pack(fill="x", pady=(6, 0))

    def build_tabs(self):
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=18, pady=(6, 4))
        log_tab = tk.Frame(nb, bg=PANEL)
        parts_tab = tk.Frame(nb, bg=PANEL)
        nb.add(log_tab, text="  Defect & fault log  ")
        nb.add(parts_tab, text="  Parts & bins  ")

        self.log = ttk.Treeview(log_tab, columns=("tick", "stage", "item", "reason"),
                                show="headings", height=8)
        for col, text, width in (("tick", "Tick", 60), ("stage", "Stage", 150),
                                 ("item", "Item", 160), ("reason", "Reason", 420)):
            self.log.heading(col, text=text, anchor="w")
            self.log.column(col, width=width, anchor="w")
        self.log.tag_configure("fault", foreground=RED)
        self.log.pack(fill="both", expand=True, padx=2, pady=2)

        self.tree = ttk.Treeview(parts_tab, columns=("bin", "made", "rej"), height=10)
        self.tree.heading("#0", text="Part / sub-assembly")
        self.tree.heading("bin", text="In bin")
        self.tree.heading("made", text="Made")
        self.tree.heading("rej", text="Rejected")
        self.tree.column("#0", width=260)
        for c in ("bin", "made", "rej"):
            self.tree.column(c, width=90, anchor="center")
        for name in list(PARTS) + list(SUBS):
            self.tree.insert("", "end", iid=name, text=name.replace("_", " "))
        self.tree.pack(fill="both", expand=True, padx=2, pady=2)

        self.pm_lbl = tk.Label(self.root, bg=BG, fg=BLUE, font=(FONT, 10), anchor="w")
        self.pm_lbl.pack(fill="x", padx=18, pady=(0, 10))

    # ---- buttons -----------------------------------------------------------------
    def on_start(self):
        self.line.start()

    def on_stop(self):
        self.line.stop()

    def on_reset(self):
        if self.line.state == State.DOWNTIME:
            if self.line.servo_temp <= TEMP_RESET:
                self.line.reset_fault()
        elif self.line.state != State.SCHEDULED:
            self.line.reset()
            self.logged = 0
            self.sent = 0
            for item in self.log.get_children():
                self.log.delete(item)

    # ---- main loop -----------------------------------------------------------------
    def loop(self):
        self.line.step()
        while self.line.events:
            ev = self.line.events.pop(0)
            ev["duration_s"] = ev.pop("duration_ticks") * TICK_MS // 1000
            post_to_cmms(ev)
        self.refresh()
        self.send_to_db()
        self.root.after(TICK_MS, self.loop)

    # ---- drawing -------------------------------------------------------------------
    def refresh(self):
        ln = self.line
        color = STATE_COLORS[ln.state]
        for w in (self.banner, self.state_lbl, self.msg_lbl):
            w.config(bg=color)
        self.state_lbl.config(text=ln.state.value.upper())
        self.msg_lbl.config(text=self.state_message())

        product_defects = sum(ln.rejected.values()) + ln.arms_rejected
        self.kpi["shipped"].config(text=str(ln.arms_shipped))
        self.kpi["rejected"].config(text=str(ln.arms_rejected))
        self.kpi["defects"].config(text=str(product_defects))
        yield_pct = 100.0 * ln.arms_shipped / ln.arms_built if ln.arms_built else 100.0
        self.kpi["yield"].config(text="%.1f %%" % yield_pct)
        self.temp_lbl.config(text="%.1f C" % ln.temp_sensor)
        self.draw_temp_bar()
        self.draw_flow()

        if self.db.ok:
            self.db_lbl.config(text="InfluxDB  connected", fg=GREEN)
        else:
            self.db_lbl.config(text="InfluxDB  offline", fg=RED)
        ok = cmms_status["ok"]
        self.cmms_lbl.config(text="CMMS  " + ("connected" if ok else "waiting" if ok is None else "offline"),
                             fg=GREEN if ok else MUTED if ok is None else RED)

        for name in list(PARTS) + list(SUBS):
            self.tree.item(name, values=(len(ln.bins[name]), ln.produced[name], ln.rejected[name]))
        for d in ln.defects[self.logged:]:
            tag = ("fault",) if d.stage == "machine" else ()
            self.log.insert("", 0, values=(d.tick, d.stage, d.item.replace("_", " "), d.reason), tags=tag)
        self.logged = len(ln.defects)

        if ln.state == State.SCHEDULED:
            self.pm_lbl.config(text="Planned inspection in progress")
        else:
            left = (PM_INTERVAL_TICKS - ln.run_ticks) * TICK_MS // 1000
            self.pm_lbl.config(text="Next scheduled inspection (every 2 weeks of factory time, "
                                    "shown as 2.5 min): in %d s of run time" % left)

    def state_message(self):
        ln = self.line
        if ln.state == State.PRODUCTIVE:
            return "Line running"
        if ln.state == State.STANDBY:
            return "Line stopped - press START to produce"
        if ln.state == State.SCHEDULED:
            return "Planned inspection: %d s remaining" % (ln.pm_left * TICK_MS // 1000)
        if ln.servo_temp > TEMP_RESET:
            return "FAULT: %s - cooling down, RESET available below %d C" % (ln.fault, TEMP_RESET)
        return "FAULT: %s - press RESET" % ln.fault

    def draw_temp_bar(self):
        cv = self.temp_bar
        cv.delete("all")
        lo, hi = TEMP_AMBIENT, 80.0
        width = int(cv["width"])

        def x(temp):
            return int(width * (min(max(temp, lo), hi) - lo) / (hi - lo))

        t = self.line.servo_temp
        fill = GREEN if t < TEMP_RESET + 10 else YELLOW if t < TEMP_FAULT - 5 else RED
        cv.create_rectangle(0, 0, x(t), 16, fill=fill, width=0)
        for mark in (TEMP_RESET, TEMP_FAULT):
            cv.create_line(x(mark), 0, x(mark), 16, fill=TEXT)

    def stages(self):
        ln = self.line
        comp_made = sum(ln.produced[n] for n in PARTS)
        comp_rej = sum(ln.rejected[n] for n in PARTS)
        sub_made = sum(ln.produced[n] for n in SUBS)
        sub_rej = sum(ln.rejected[n] for n in SUBS)
        return [("Component makers", comp_made, None),
                ("Component QC", comp_made - comp_rej, comp_rej),
                ("Sub-assembly", sub_made - sub_rej, sub_rej),
                ("Final assembly", ln.arms_built, None),
                ("Final QC", ln.arms_shipped, ln.arms_rejected),
                ("Packaging", ln.arms_shipped, None)]

    def draw_flow(self):
        cv = self.flow
        cv.delete("all")
        stages = self.stages()
        width = max(cv.winfo_width(), 900)
        gap, h = 26, 96
        w = (width - gap * (len(stages) - 1) - 4) / len(stages)
        edge = STATE_COLORS[self.line.state]
        for i, (title, count, rejected) in enumerate(stages):
            x0 = 2 + i * (w + gap)
            cv.create_rectangle(x0, 4, x0 + w, 4 + h, fill=PANEL2, outline=edge, width=2)
            cv.create_text(x0 + w / 2, 20, text=title, fill=MUTED, font=(FONT, 10, "bold"))
            cv.create_text(x0 + w / 2, 52, text=str(count), fill=TEXT, font=(FONT, 22, "bold"))
            if rejected is not None:
                cv.create_text(x0 + w / 2, 84, text="rejected: %d" % rejected, fill=RED, font=(FONT, 10))
            if i < len(stages) - 1:
                cv.create_line(x0 + w + 3, 4 + h / 2, x0 + w + gap - 3, 4 + h / 2,
                               fill=MUTED, width=2, arrow="last")

    # ---- database --------------------------------------------------------------------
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


if __name__ == "__main__":
    window = tk.Tk()
    window.geometry("1180x800")
    App(window)
    window.mainloop()
