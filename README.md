# Robotic Arm Production Line

Python simulation of a production line that builds a **3-DOF robotic arm**, with a defect-aware backend,
an operator HMI, a time-series database (InfluxDB) and a Grafana dashboard. A separate CMMS web app
handles planned and unplanned downtime.

Course: Advanced Programming (SRH, Applied Mechatronics) - Shams Abid

![HMI](screenshots/hmi_v2.png)

## What it does

- **Backend** (`arm_backend.py`): simulates 14 part makers, component QC, six sub-assemblies, final assembly,
  final calibration QC and packaging. Every rejected item is logged with the **stage, item and reason**.
- **HMI** (`hmi.py`, Tkinter): START / STOP / RESET, production state, fault banner, KPI cards,
  process-flow view, defect log and part bins.
- **InfluxDB + Grafana**: the HMI writes the assembly servo temperature, the machine state, the shipped and
  rejected counts and every defect event. The Grafana dashboard visualises them.
- **CMMS integration**: scheduled and unscheduled downtimes are posted to the CMMS web app, which shows
  them in a calendar (separate repository, see below).

## Machine states (E10)

| State | Meaning | Colour |
|---|---|---|
| Productive | Line is producing | green |
| Standby | Line stopped by the operator | yellow |
| Unscheduled Downtime | Fault: assembly servo overheat | red |
| Scheduled Downtime | Planned inspection every 2 weeks | blue |

## The product: 3-DOF robotic arm (14 parts)

Base plate, turntable bracket, shoulder bracket, servo (x4), servo horn (x4), link 1, link 2, gripper body,
gripper finger (x2), pivot pin (x2), controller board, power connector, wiring harness, M3 screw kit.

Sub-assemblies: base joint, shoulder joint, elbow joint, gripper, controller unit, arm structure.
Final assembly, then a calibration test and packaging.

### Defect reasons

| Stage | Item | Reason |
|---|---|---|
| Component QC | Link 1 / Link 2 | Bent, wrong length |
| Component QC | Servo | Jitters under load, does not reach full range |
| Component QC | Gripper finger | Fingers do not close evenly |
| Component QC | Controller board | Firmware flash failed |
| Component QC | Wiring harness | Loose wire connection |
| Component QC | Pivot pin | Loose fit |
| Sub-assembly test | Joints, gripper, controller unit, arm structure | Range-of-motion / open-close / self-test failed, structure not straight |
| Final QC | Robot arm | Position error above tolerance |

Every part has its own defect rate and reasons (see `PARTS` and `SUBS` in `arm_backend.py`).

## Simulation model

- One tick = 0.5 s. The assembly servo heats with a random **load per work cycle** and cools through a fan
  whose efficiency **degrades with run time**. At **70 C** the line goes into Unscheduled Downtime;
  RESET is possible once the servo is below **45 C**.
- **Preventive maintenance:** every 2 weeks of factory time the line stops for an inspection. In the demo,
  2 weeks are compressed into 300 productive ticks (2.5 min); the inspection lasts 40 ticks and services the fan.
- In simulation runs, the biweekly inspection roughly halved the number of overheat faults
  (`PM_ENABLED` in `arm_backend.py` switches it off for comparison).
- The thermal model is simplified and not a physical simulation.

## How to run

Requirements: Python 3.10+ and Docker Desktop.

1. Start InfluxDB and Grafana:
   ```
   docker compose up -d
   ```
2. Install the Python packages:
   ```
   python -m pip install -r requirements.txt
   ```
3. Start the HMI:
   ```
   python hmi.py
   ```
   Press START. The HMI also runs without Docker; the top right then shows `InfluxDB offline`.

| Service | URL | Login |
|---|---|---|
| Grafana | http://localhost:3300 | admin / admin |
| InfluxDB | http://localhost:8086 | admin / admin12345 |

InfluxDB organisation `lecture`, bucket `factory`, token `my-super-secret-token`
(demo credentials from `docker-compose.yml`).

### Grafana dashboard

1. Add a data source: **InfluxDB**, query language **Flux**, URL `http://influxdb:8086`,
   organisation `lecture`, token `my-super-secret-token`, default bucket `factory`.
2. Import `dashboard.json` (Dashboards, New, Import) and select that data source.

Panels: assembly servo temperature, machine state timeline, arms shipped, defects by reason.

![Grafana](screenshots/grafana_dashboard.png)

## InfluxDB data model

| Measurement | Tags | Fields |
|---|---|---|
| `machine` | `line=A` | `temperature`, `parts_total`, `rejected_total`, `state` |
| `defect` | `line`, `stage`, `item`, `reason` | `count` |

![InfluxDB Data Explorer](screenshots/influx_data_explorer.png)

## CMMS (downtime and maintenance)

The CMMS web app lives in a separate repository: https://github.com/Shakiwwi/CMMS

```
cd CMMS/CMMS
python cmms_app.py
```

Open http://localhost:5000. The HMI posts each downtime event to `/api/downtime`; the **Downtime** page
shows the biweekly inspection calendar and the fault log, and the **Alerts** page lists overdue equipment.
The HMI works without the CMMS running.

![CMMS downtime](screenshots/cmms_downtime.png)

![CMMS alerts](screenshots/cmms_alerts.png)

## Repository structure

```
arm_backend.py        production line logic, defects, thermal model, downtime states
hmi.py                Tkinter HMI + InfluxDB writer + CMMS reporting
docker-compose.yml    InfluxDB 2.7 and Grafana 11
dashboard.json        exported Grafana dashboard
requirements.txt      Python dependencies
screenshots/          HMI, Grafana, InfluxDB and CMMS screenshots
```

## HMI development

| | Early version | Final version |
|---|---|---|
| **Running** | ![v1 running](screenshots/hmi_v1.png) | ![v2 running](screenshots/hmi_v2.png) |
| **Fault** | ![v1 fault](screenshots/hmi_v1_fault.png) | ![v2 fault](screenshots/hmi_v2_fault.png) |

More early versions are in `screenshots/early_versions/`.

## AI use

AI assistance (Claude) was used for planning, code and debugging. The prompts, outputs and error fixes are
documented in the appendix of the project report.
