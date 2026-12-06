"""
Synthetic Data Generator for IBPS.
Generates:
1. Deterministic one-week demo fixture (29 tasks, 17 block windows, 2 corridors, daily trains in both
   directions and goods forecasts) with same-section work from several departments, a narrow-window
   critical task, crew limits, incompatible tasks, precedence and an emergency task for the what-if demo.
2. Scaled synthetic dataset (200 tasks, 40 blocks, 60 trains, 12 corridors) with fixed random seed.
"""

from datetime import datetime, timedelta
import json
import math
import random
from typing import List, Dict, Any, Tuple

from app.core.clock import ist_datetime
from app.domain.location import parse_km, section_for_km, section_from_location
from app.data.sections import load_section, power_block_line
from app.domain.lines import block_covers
from app.domain.models import (
    BlockWindow,
    CrewPool,
    GoodsForecast,
    Machine,
    MaintenanceTask,
    ResourcePools,
    TrainMovement,
)
from app.domain.enums import (
    Department,
    Severity,
    TaskStatus,
    TrainType,
    Direction,
    Line,
    TrafficDensity,
)


# Whether the OHE of the UP and DN lines is common (so a power block needs both lines).
# KYN-PUN takes it from data/sections/KYN-KJT.json; CSTM-KYN is a synthetic attribute.
FIXTURE_OHE_COMMON = {"CSTM-KYN": False}


def fixture_work_line(location: str) -> Line:
    """Synthetic line of a fixture task's work: UP in even 10 km sections, DN in odd ones."""
    km = parse_km(location) or 0.0
    return Line.UP if int(km // 10) % 2 == 0 else Line.DN


def get_demo_fixture_data() -> Tuple[List[MaintenanceTask], List[BlockWindow], List[TrainMovement], List[GoodsForecast], MaintenanceTask]:
    """
    Hand-built, deterministic one-week demo fixture (synthetic data, not taken from any
    live railway system).

    Horizon: Tue 1 Sep 2026 (day 1) to Mon 7 Sep 2026 (day 7) on two double-line
    corridors, CSTM-KYN (KM 0-54) and KYN-PUN (KM 54-192). Blocks are per line (P29):
    every night, inside the same 00:30-04:30 envelope, each corridor offers an UP-line
    block (BLK-xx-NIGHT-dd-UP) and a DN-line block (BLK-xx-NIGHT-dd-DN); KYN-PUN, whose
    OHE is common to both lines, also offers a full traffic block on both lines
    (BLK-KP-NIGHT-dd, line BOTH), which a power block needs. Three short day windows are
    single-line blocks. Goods traffic is forecast for every night and every working day.

    Trains: KYN-PUN carries the real KYN-KJT timetable (data/sections/KYN-KJT.json,
    built by hand from public timings; 58 UP and 62 DN paths a day, each timed at KYN and
    KJT). That section is the first 46 km of the corridor; work further towards Pune is
    planned against the same trains (an approximation: beyond Karjat the mail/express
    trains pass later and the Karjat locals do not run). CSTM-KYN keeps a synthetic
    timetable of 7 trains a day. A train conflicts only with blocks on its line or BOTH.

    Lines of the work (synthetic): ENGINEERING and S&T work is on the UP line in even
    10 km sections (KM 0-10, 20-30, ...) and on the DN line in odd ones; TRD work takes
    BOTH lines on KYN-PUN (common OHE, data/sections/KYN-KJT.json `ohe_common`) and the
    section's line on CSTM-KYN (OHE not common: FIXTURE_OHE_COMMON).

    The task list is a weekly block programme as the three departments would submit it:
    each request has a "ready from" date (material, machine or crew availability) and a
    "complete by" date. Two situations in it are what the comparison page shows:

    1. Same-section work from different departments. Three track sections have work
       from two or three departments in the same week (KYN-PUN KM 100-110, KYN-PUN
       KM 50-60, CSTM-KYN KM 30-40). Each request is ready on a different night, so a
       planner that books every request into its earliest free possession opens a
       separate possession per department; one shared possession can serve all of them.
    2. A narrow-window critical defect. TASK-SNT-009 (point machine replacement at
       CSTM-KYN KM 41/2) can only be done on night 4 (the spare arrives on day 4 and the
       temporary clamp is only cleared until the end of day 4). TASK-ENG-010 (rail
       renewal at KM 44, ready the same night, due by the end of the week) scores
       higher on priority because it is 6 days overdue, and both together need more crew
       and time than one night possession has. Earliest-first booking gives night 4 to
       the rail renewal and leaves the critical point machine unscheduled.

    One low-value job (TASK-ENG-006, routine curve lubrication) fits only the day-1
    early-morning UP-line window (BLK-KP-ENG-EARLY), which UP trains run through.

    Constraints kept visible: a precedence pair (TASK-TRD-002 before TASK-ENG-004), an
    incompatible pair (TASK-ENG-HEAVY-009 / TASK-TRD-INCOMP-009), a midday DN-line window
    with day traffic (BLK-KP-DAY-PEAK), and an emergency task for the what-if demo
    (EMERGENCY-ENG-999).
    """
    base_t = ist_datetime(2026, 9, 1)

    def at(day: int, hour: int, minute: int = 0) -> datetime:
        """Time on fixture day `day` (0 = Tue 1 Sep 2026)."""
        return base_t + timedelta(days=day, hours=hour, minutes=minute)

    def ready_from(day: int) -> datetime:
        return at(day, 0)

    def complete_by(day: int) -> datetime:
        """End of fixture day `day`: the night possession of that day and any day window still count."""
        return at(day, 23, 59)

    all_departments = [Department.ENGINEERING, Department.S_AND_T, Department.TRD]
    corridor_code = {"CSTM-KYN": "CK", "KYN-PUN": "KP"}

    # =============================================================
    # BLOCK WINDOWS (per line, P29)
    # Every night, 00:30-04:30, each corridor offers an UP-line and a DN-line block;
    # KYN-PUN (common OHE) also offers a full traffic block on BOTH lines, the only kind
    # a power block there can use. KYN-PUN (ghat and mixed traffic) allows 4 jobs and 12
    # staff at a time per block; CSTM-KYN (suburban) 3 jobs and 10 staff.
    # =============================================================
    kp_section = load_section("KYN-KJT")
    ohe_common = {"KYN-PUN": kp_section.ohe_common, "CSTM-KYN": FIXTURE_OHE_COMMON["CSTM-KYN"]}
    block_windows: List[BlockWindow] = []
    for corridor, slots, crew in (("KYN-PUN", 4, 12), ("CSTM-KYN", 3, 10)):
        night_lines = ([Line.BOTH] if ohe_common[corridor] else []) + [Line.UP, Line.DN]
        for day in range(7):
            for line in night_lines:
                suffix = "" if line == Line.BOTH else f"-{line.value}"
                block_windows.append(BlockWindow(
                    block_id=f"BLK-{corridor_code[corridor]}-NIGHT-{day + 1:02d}{suffix}",
                    corridor_id=corridor,
                    line=line,
                    start_time=at(day, 0, 30),
                    end_time=at(day, 4, 30),
                    available_capacity=slots,
                    resource_capacity=crew,
                    safety_constraints=["POWER_BLOCK_AVAILABLE", "TRAFFIC_BLOCK_GRANTED"],
                    permitted_departments=all_departments,
                    traffic_density=TrafficDensity.LOW,
                ))
    block_windows += [
        # Engineering-only early-morning UP-line window after night 1 on KYN-PUN. UP trains
        # pass during it, so using it costs train disruption.
        BlockWindow(
            block_id="BLK-KP-ENG-EARLY",
            corridor_id="KYN-PUN",
            line=Line.UP,
            start_time=at(0, 5, 0),
            end_time=at(0, 7, 0),
            available_capacity=2,
            resource_capacity=6,
            safety_constraints=["TRAFFIC_BLOCK_GRANTED"],
            permitted_departments=[Department.ENGINEERING],
            traffic_density=TrafficDensity.MEDIUM,
        ),
        # Midday DN-line window on day 2 on KYN-PUN, in the day traffic.
        BlockWindow(
            block_id="BLK-KP-DAY-PEAK",
            corridor_id="KYN-PUN",
            line=Line.DN,
            start_time=at(1, 11, 0),
            end_time=at(1, 13, 30),
            available_capacity=3,
            resource_capacity=8,
            safety_constraints=["TRAFFIC_BLOCK_GRANTED"],
            permitted_departments=[Department.ENGINEERING, Department.S_AND_T],
            traffic_density=TrafficDensity.HIGH,
        ),
        # Midday off-peak DN-line window on day 3 on CSTM-KYN (no power block, so no TRD
        # work).
        BlockWindow(
            block_id="BLK-CK-DAY-03",
            corridor_id="CSTM-KYN",
            line=Line.DN,
            start_time=at(2, 12, 30),
            end_time=at(2, 14, 30),
            available_capacity=2,
            resource_capacity=6,
            safety_constraints=["TRAFFIC_BLOCK_GRANTED"],
            permitted_departments=[Department.ENGINEERING, Department.S_AND_T],
            traffic_density=TrafficDensity.MEDIUM,
        ),
    ]

    # =============================================================
    # TRAIN MOVEMENTS. KYN-PUN: the real KYN-KJT timetable (data/sections/KYN-KJT.json),
    # every day of the week. CSTM-KYN: a synthetic daily timetable, both directions
    # (train_id prefix, type, direction, start h, start m, minutes on the corridor,
    # operational priority, disruption penalty); no synthetic train runs inside 00:30-04:30.
    # =============================================================
    train_movements: List[TrainMovement] = kp_section.train_movements(base_t, 7, corridor_id="KYN-PUN")
    daily_timetable = {
        "CSTM-KYN": [
            ("TRN-SUB-97001", TrainType.PASSENGER, Direction.UP, 4, 45, 45, 3, 150.0),
            ("TRN-SUB-97002", TrainType.PASSENGER, Direction.DOWN, 5, 0, 45, 3, 150.0),
            ("TRN-MEX-12123", TrainType.MAIL_EXPRESS, Direction.UP, 7, 10, 45, 2, 300.0),
            ("TRN-SUB-97041", TrainType.PASSENGER, Direction.DOWN, 13, 10, 45, 3, 150.0),
            ("TRN-RAJ-22221", TrainType.RAJDHANI_EXPRESS, Direction.DOWN, 15, 10, 45, 1, 800.0),
            ("TRN-MEX-12124", TrainType.MAIL_EXPRESS, Direction.DOWN, 18, 20, 45, 2, 300.0),
            ("TRN-RAJ-22222", TrainType.RAJDHANI_EXPRESS, Direction.UP, 23, 15, 45, 1, 800.0),
        ],
    }
    for corridor, timetable in daily_timetable.items():
        for day in range(7):
            for prefix, train_type, direction, hour, minute, minutes, priority, penalty in timetable:
                start = at(day, hour, minute)
                train_movements.append(TrainMovement(
                    train_id=f"{prefix}-D{day + 1}",
                    corridor_id=corridor,
                    train_type=train_type,
                    direction=direction,
                    start_time=start,
                    end_time=start + timedelta(minutes=minutes),
                    operational_priority=priority,
                    disruption_penalty=penalty,
                ))

    # =============================================================
    # GOODS FORECAST: light at night, heavy in the day, every day on both corridors.
    # =============================================================
    goods_forecast: List[GoodsForecast] = []
    for corridor, night_trains, day_trains in (("KYN-PUN", 2, 7), ("CSTM-KYN", 1, 4)):
        for day in range(7):
            goods_forecast.append(GoodsForecast(
                corridor_id=corridor,
                time_window=f"D{day + 1}_NIGHT_00_06",
                start_time=at(day, 0),
                end_time=at(day, 6),
                expected_goods_trains=night_trains,
                probability=0.6,
                traffic_density=TrafficDensity.LOW,
            ))
            goods_forecast.append(GoodsForecast(
                corridor_id=corridor,
                time_window=f"D{day + 1}_DAY_09_17",
                start_time=at(day, 9),
                end_time=at(day, 17),
                expected_goods_trains=day_trains,
                probability=0.9,
                traffic_density=TrafficDensity.HIGH,
            ))

    # =============================================================
    # MAINTENANCE TASKS
    # (task_id, department, asset_id, asset_type, corridor, location, defect_type,
    #  severity, criticality, safety_risk, overdue_days, duration_min, crew, machines,
    #  ready-from day, complete-by day, traffic_criticality)
    # =============================================================
    # Machines (P28): ids of the named machines in get_demo_fixture_resources(). Work on
    # the contact wire, droppers, cantilevers and section insulators needs a tower wagon;
    # turnout tamping, ballast cleaning, the crane job and the rail renewal (rails carried
    # on a UTV) need their machine. Hand tools travel with the gang and are not listed.
    # overdue_days obey MAX_DAYS_PAST_DUE (P26a): TASK-ENG-011 (5 -> 3), TASK-ENG-003A
    # (8 -> 3) and TASK-SNT-002 (9 -> 4) were lowered to the most the rule allows; no
    # other field changed.
    E, S, T = Department.ENGINEERING, Department.S_AND_T, Department.TRD
    CRIT, MAJ, MIN, ROUT = Severity.CRITICAL, Severity.MAJOR, Severity.MINOR, Severity.ROUTINE
    rows = [
        # ---- KYN-PUN ------------------------------------------------------------
        # Rail fracture under a temporary clamp: first two nights only.
        ("TASK-ENG-001", E, "TRK-KP-127", "RAIL_TRACK", "KYN-PUN", "KM 127/3-127/5", "SEVERE_RAIL_FRACTURE",
         CRIT, 96, 98, 3, 150, 4, [], 0, 1, 90),
        # Section KM 100-110 (turnout at KM 104/2): Engineering, S&T and TRD all need it.
        # The tamping machine leaves the section after day 5, so night 5 is the only night
        # all three can share.
        ("TASK-ENG-002", E, "TRK-KP-104", "TURNOUT", "KYN-PUN", "KM 104/2", "TURNOUT_SLACK_TAMPING",
         MAJ, 75, 65, 4, 120, 3, ["TAMP-KYN-01"], 0, 4, 70),
        ("TASK-SNT-001", S, "SIG-KP-204", "POINT_MACHINE", "KYN-PUN", "KM 104/2", "POINT_MACHINE_CONTACT_WEAR",
         MAJ, 80, 70, 5, 90, 2, [], 2, 6, 70),
        ("TASK-TRD-001", T, "OHE-KP-304", "OHE_CANTILEVER", "KYN-PUN", "KM 104/2-104/6", "CANTILEVER_STAGGER_ADJUSTMENT",
         MAJ, 70, 60, 3, 110, 3, ["TW-KYN-01"], 4, 6, 70),
        # Section KM 50-60 (bridge at KM 55): isolator work must finish before the girder
        # work (precedence); S&T bonding on the bridge approach can share either possession.
        ("TASK-TRD-002", T, "OHE-KP-501", "ISOLATOR_SWITCH", "KYN-PUN", "KM 55/1", "ISOLATOR_CONTACT_REFURBISHMENT",
         MAJ, 78, 75, 3, 100, 3, [], 0, 6, 65),
        ("TASK-ENG-004", E, "BRG-KP-502", "STEEL_GIRDER_BRIDGE", "KYN-PUN", "KM 55/2", "BRIDGE_GIRDER_RIVET_TIGHTENING",
         MAJ, 82, 80, 4, 120, 4, [], 0, 6, 65),
        ("TASK-SNT-006", S, "SIG-KP-506", "TRACK_CIRCUIT", "KYN-PUN", "KM 55/6", "RAIL_BOND_CORROSION",
         MIN, 55, 50, 2, 60, 2, [], 3, 6, 60),
        # Section KM 60-70: a crane may not work while the OHE is charged for testing.
        ("TASK-ENG-HEAVY-009", E, "TRK-KP-990", "RAIL_CRANE", "KYN-PUN", "KM 60/0", "HEAVY_RAIL_CRANE_TURNOUT_INSERTION",
         MAJ, 76, 70, 2, 180, 5, ["CRANE-KYN-01"], 1, 6, 60),
        ("TASK-TRD-INCOMP-009", T, "OHE-KP-991", "OHE_LIVE_TEST", "KYN-PUN", "KM 60/0", "OHE_25KV_CHARGING_SAFETY_TEST",
         MAJ, 74, 72, 2, 90, 3, [], 1, 6, 60),
        # Other KYN-PUN work, each in its own section.
        ("TASK-ENG-006", E, "TRK-KP-088", "CURVE_TRACK", "KYN-PUN", "KM 88/0", "CURVE_WEAR_RAIL_LUBRICATION",
         ROUT, 30, 25, 0, 50, 2, [], 0, 6, 40),
        ("TASK-SNT-004", S, "SIG-KP-315", "TRACK_CIRCUIT", "KYN-PUN", "KM 92/4", "RELAY_CONTACT_RESISTANCE_CHECK",
         MIN, 50, 45, 1, 60, 2, [], 0, 6, 55),
        ("TASK-TRD-005", T, "OHE-KP-420", "TENSION_BALANCER", "KYN-PUN", "KM 76/1", "AUTO_TENSIONING_PULLEY_CLEANING",
         ROUT, 38, 30, 0, 55, 2, [], 0, 6, 45),
        ("TASK-ENG-011", E, "TRK-KP-142", "RAIL_WELD", "KYN-PUN", "KM 142/6", "USFD_DEFECTIVE_WELD",
         CRIT, 88, 90, 3, 120, 4, [], 0, 3, 85),
        ("TASK-SNT-010", S, "SIG-KP-163", "SIGNAL_ASPECT", "KYN-PUN", "KM 163/2", "LED_SIGNAL_LAMP_LUX_DROP",
         MIN, 45, 40, 1, 45, 2, [], 0, 6, 60),
        ("TASK-SNT-011", S, "SIG-KP-131", "TRACK_CIRCUIT", "KYN-PUN", "KM 131/4", "TRACK_CIRCUIT_INTERMITTENT_FAILURE",
         CRIT, 88, 90, 3, 90, 2, [], 0, 3, 80),
        ("TASK-TRD-008", T, "OHE-KP-171", "DROPPER_WIRE", "KYN-PUN", "KM 171/0-171/4", "CURRENT_CARRYING_DROPPER_REPLACEMENT",
         ROUT, 35, 30, 0, 60, 2, ["TW-KYN-01"], 0, 6, 50),
        # ---- CSTM-KYN -----------------------------------------------------------
        # Section KM 10-20.
        ("TASK-ENG-003A", E, "TRK-CK-012", "RAIL_TRACK", "CSTM-KYN", "KM 12/0-12/8", "DEEP_SCREENING_BALLAST",
         CRIT, 90, 88, 3, 180, 6, ["BCM-CSTM-01"], 0, 3, 85),
        ("TASK-SNT-002", S, "SIG-CK-110", "AXLE_COUNTER", "CSTM-KYN", "KM 18/4", "DIGITAL_AXLE_COUNTER_RESET_DRIFT",
         CRIT, 94, 92, 4, 80, 2, [], 0, 2, 90),
        ("TASK-TRD-003", T, "OHE-CK-405", "INSULATOR", "CSTM-KYN", "KM 16/1", "PORCELAIN_INSULATOR_FLASH_MARK",
         MAJ, 70, 65, 2, 75, 2, [], 0, 6, 80),
        # Routine Engineering work near Kalyan (KM 50-54), where no other department has work.
        ("TASK-ENG-003B", E, "TRK-CK-051", "RAIL_TRACK", "CSTM-KYN", "KM 51/1-51/6", "ROUTINE_SLEEPER_INSPECTION",
         ROUT, 30, 25, 0, 90, 4, [], 0, 6, 40),
        # Section KM 30-40: Engineering, S&T and TRD all need it.
        ("TASK-ENG-007", E, "TRK-CK-032", "EXPANSION_JOINT", "CSTM-KYN", "KM 32/8", "SWITCH_EXPANSION_JOINT_GAP_ADJUSTMENT",
         MAJ, 74, 70, 3, 90, 3, [], 0, 6, 75),
        ("TASK-SNT-005", S, "SIG-CK-220", "INTEGRATED_POWER_SUPPLY", "CSTM-KYN", "KM 35/0", "IPS_BATTERY_BANK_VOLTAGE_IMBALANCE",
         MIN, 55, 45, 2, 70, 2, [], 1, 6, 65),
        ("TASK-TRD-006", T, "OHE-CK-334", "SECTION_INSULATOR", "CSTM-KYN", "KM 33/5", "SECTION_INSULATOR_RUNNER_WEAR",
         MAJ, 72, 68, 2, 80, 2, ["TW-TNA-01"], 4, 6, 75),
        # Section KM 40-50: the narrow-window critical point machine and the rail renewal.
        ("TASK-SNT-009", S, "SIG-CK-412", "POINT_MACHINE", "CSTM-KYN", "KM 41/2", "POINT_MACHINE_MOTOR_BURNT",
         CRIT, 85, 90, 0, 180, 5, [], 3, 3, 80),
        ("TASK-ENG-010", E, "TRK-CK-044", "RAIL_TRACK", "CSTM-KYN", "KM 44/0-44/6", "RAIL_RENEWAL_HEAD_WEAR",
         MAJ, 82, 76, 6, 210, 6, ["UTV-CSTM-01"], 3, 6, 80),
        # Other CSTM-KYN work.
        ("TASK-TRD-007", T, "OHE-CK-263", "CONTACT_WIRE", "CSTM-KYN", "KM 26/3", "CONTACT_WIRE_WEAR_LIMIT",
         MAJ, 76, 70, 3, 100, 3, ["TW-TNA-01"], 0, 6, 80),
        ("TASK-SNT-008", S, "SIG-CK-071", "SIGNAL_ASPECT", "CSTM-KYN", "KM 7/1", "LED_SIGNAL_LAMP_LUX_DROP",
         MIN, 45, 40, 1, 45, 2, [], 0, 6, 70),
        ("TASK-SNT-012", S, "SIG-CK-046", "SIGNAL_CABLE", "CSTM-KYN", "KM 4/6", "SIGNAL_CABLE_INSULATION_FAULT",
         CRIT, 86, 88, 2, 100, 2, [], 0, 4, 80),
        ("TASK-ENG-012", E, "TRK-CK-048", "LONG_WELDED_RAIL", "CSTM-KYN", "KM 48/2-48/9", "LWR_DESTRESSING",
         MIN, 60, 55, 1, 150, 5, [], 0, 6, 60),
    ]
    tasks: List[MaintenanceTask] = []
    for (task_id, dept, asset_id, asset_type, corridor, location, defect, severity, criticality, safety,
         overdue, duration, crew, resources, ready_day, due_day, traffic) in rows:
        tasks.append(MaintenanceTask(
            task_id=task_id,
            department=dept,
            asset_id=asset_id,
            asset_type=asset_type,
            corridor_id=corridor,
            location=location,
            defect_type=defect,
            severity=severity,
            criticality=float(criticality),
            safety_risk=float(safety),
            overdue_days=overdue,
            estimated_duration_min=duration,
            crew_required=crew,
            resource_requirements=resources,
            earliest_start=ready_from(ready_day),
            deadline=complete_by(due_day),
            traffic_criticality=float(traffic),
        ))
    by_id = {t.task_id: t for t in tasks}
    by_id["TASK-ENG-004"].precedence = ["TASK-TRD-002"]
    by_id["TASK-ENG-HEAVY-009"].incompatible_tasks = ["TASK-TRD-INCOMP-009"]
    by_id["TASK-TRD-INCOMP-009"].incompatible_tasks = ["TASK-ENG-HEAVY-009"]
    # The lubricator cart is on the section only on the morning of day 1, so the routine
    # curve lubrication fits only BLK-KP-ENG-EARLY, which a passenger train and a mail
    # express run through. Booking it costs more train disruption than the job is worth.
    by_id["TASK-ENG-006"].earliest_start = at(0, 5, 0)
    by_id["TASK-ENG-006"].deadline = at(0, 7, 0)

    # -------------------------------------------------------------
    # EMERGENCY TASK (what-if demo): sudden transverse rail crack on KYN-PUN that must
    # be repaired in the first night possession.
    # -------------------------------------------------------------
    emergency_task = MaintenanceTask(
        task_id="EMERGENCY-ENG-999",
        department=Department.ENGINEERING,
        asset_id="TRK-KP-118",
        asset_type="RAIL_TRACK",
        corridor_id="KYN-PUN",
        location="KM 118/6",
        defect_type="SUDDEN_TRANSVERSE_RAIL_CRACK",
        severity=Severity.CRITICAL,
        criticality=100.0,
        safety_risk=100.0,
        overdue_days=0,
        estimated_duration_min=120,
        crew_required=4,
        resource_requirements=[],
        earliest_start=base_t,
        deadline=base_t + timedelta(days=1),
        traffic_criticality=95.0,
    )

    # Track sections (SECTION_LENGTH_KM-long stretches) from each task's KM post. Only
    # departments working in the same section of a block, on compatible lines, count as
    # clubbed. Lines (synthetic, P29): UP in even 10 km sections, DN in odd ones; a TRD
    # power block takes BOTH lines where the corridor's OHE is common.
    for task in tasks + [emergency_task]:
        task.section_id = section_from_location(task.corridor_id, task.location)
        task.line = power_block_line(task.department, fixture_work_line(task.location), ohe_common[task.corridor_id])

    return tasks, block_windows, train_movements, goods_forecast, emergency_task


def get_demo_fixture_resources() -> ResourcePools:
    """Crew pools and named machines of the demo fixture (P28; synthetic data).

    Depots: Engineering has a permanent-way depot per corridor (Thane for CSTM-KYN,
    Kalyan for KYN-PUN), 3 gangs of 6 each; S&T has one depot at Kalyan for both
    corridors, 4 gangs of 3; TRD has one OHE depot at Kalyan for both corridors, 3 gangs
    of 3. A task takes ceil(crew / gang size) whole gangs.

    Machines: a tower wagon on each corridor (TW-TNA-01 stabled at Thane, TW-KYN-01 at
    Kalyan), a turnout tamping machine and a 140 t breakdown crane at Kalyan, a ballast
    cleaning machine and a UTV at Thane. Every machine needs a travel/turnaround buffer
    after each use before its next one: 30 min for the tower wagons and the UTV, 60 min
    for the heavy track machines.

    The numbers were set from the fixture's crews and windows (P28) before solving with
    them, not tuned to a result.
    """
    E, S, T = Department.ENGINEERING, Department.S_AND_T, Department.TRD
    return ResourcePools(
        crew_pools=[
            CrewPool(pool_id="ENG-TNA", department=E, depot="THANE", corridor_ids=["CSTM-KYN"], gangs=3, gang_size=6),
            CrewPool(pool_id="ENG-KYN", department=E, depot="KALYAN", corridor_ids=["KYN-PUN"], gangs=3, gang_size=6),
            CrewPool(pool_id="SNT-KYN", department=S, depot="KALYAN", corridor_ids=["CSTM-KYN", "KYN-PUN"], gangs=4, gang_size=3),
            CrewPool(pool_id="TRD-KYN", department=T, depot="KALYAN", corridor_ids=["CSTM-KYN", "KYN-PUN"], gangs=3, gang_size=3),
        ],
        machines=[
            Machine(machine_id="TW-TNA-01", machine_type="TOWER_WAGON", department=T, home_corridor_id="CSTM-KYN", buffer_minutes=30),
            Machine(machine_id="TW-KYN-01", machine_type="TOWER_WAGON", department=T, home_corridor_id="KYN-PUN", buffer_minutes=30),
            Machine(machine_id="TAMP-KYN-01", machine_type="TAMPING_MACHINE", department=E, home_corridor_id="KYN-PUN", buffer_minutes=60),
            Machine(machine_id="CRANE-KYN-01", machine_type="BREAKDOWN_CRANE", department=E, home_corridor_id="KYN-PUN", buffer_minutes=60),
            Machine(machine_id="BCM-CSTM-01", machine_type="BALLAST_CLEANING_MACHINE", department=E, home_corridor_id="CSTM-KYN", buffer_minutes=60),
            Machine(machine_id="UTV-CSTM-01", machine_type="UTV", department=E, home_corridor_id="CSTM-KYN", buffer_minutes=30),
        ],
    )


# Overdue days and deadline must agree. A task that is `overdue_days` past its
# maintenance due date at the start of the planning horizon, and must be complete by
# `deadline`, spends overdue_days + (days from horizon start to deadline) past its due
# date in total. That total may not exceed the longest time a defect of that severity
# may stay open after its due date (under a temporary measure such as a clamp or a
# speed restriction). So a CRITICAL task cannot be 15 days overdue with a deadline 2
# days ahead (17 > 7). Synthetic assumption, not an Indian Railways rule.
MAX_DAYS_PAST_DUE: Dict[Severity, int] = {
    Severity.CRITICAL: 7,
    Severity.MAJOR: 14,
    Severity.MINOR: 21,
    Severity.ROUTINE: 28,
}


def days_until(deadline: datetime, horizon_start: datetime) -> int:
    """Whole days from the horizon start to the deadline, rounded up (at least 0)."""
    return max(0, math.ceil((deadline - horizon_start) / timedelta(days=1)))


def max_overdue_days(severity: Severity, deadline: datetime, horizon_start: datetime) -> int:
    """Most overdue days a task of this severity may have with this deadline (MAX_DAYS_PAST_DUE)."""
    return max(0, MAX_DAYS_PAST_DUE[severity] - days_until(deadline, horizon_start))


def overdue_is_consistent(task: MaintenanceTask, horizon_start: datetime) -> bool:
    """True if the task's overdue_days agree with its deadline (see MAX_DAYS_PAST_DUE)."""
    return 0 <= task.overdue_days <= max_overdue_days(task.severity, task.deadline, horizon_start)


def crew_hours(tasks: List[MaintenanceTask]) -> float:
    """Crew-hours of work requested: sum of duration x crew over the tasks."""
    return sum(t.estimated_duration_min * t.crew_required for t in tasks) / 60.0


def crew_hours_capacity(blocks: List[BlockWindow]) -> float:
    """Crew-hours the block windows offer: sum of window length x crew capacity."""
    return sum(b.duration_minutes * b.resource_capacity for b in blocks) / 60.0


def demand_capacity_ratio(tasks: List[MaintenanceTask], blocks: List[BlockWindow]) -> float:
    """Requested crew-hours over offered crew-hours (above 1: not all work can fit)."""
    return crew_hours(tasks) / crew_hours_capacity(blocks)


# Task types shared by the synthetic generators: (asset type, defect, base duration in
# minutes, crew) per department.
_TASK_TYPES: Dict[Department, List[Tuple[str, str, int, int]]] = {
    Department.ENGINEERING: [
        ("RAIL_TRACK", "RAIL_FRACTURE_REPAIR", 120, 4),
        ("TURNOUT", "POINT_CROSSING_TAMPING", 90, 3),
        ("BALLAST", "BALLAST_CLEANING", 150, 6),
        ("EXPANSION_JOINT", "SEJ_GAP_ADJUSTMENT", 80, 2),
        ("TRACK_STRUCTURE", "RAIL_RENEWAL", 140, 5),
    ],
    Department.S_AND_T: [
        ("POINT_MACHINE", "POINT_OVERHAUL", 90, 2),
        ("AXLE_COUNTER", "DAC_CALIBRATION", 60, 2),
        ("SIGNAL_POST", "ASPECT_REPLACEMENT", 45, 2),
        ("TRACK_CIRCUIT", "BONDING_INSPECTION", 60, 2),
        ("RELAY_RACK", "RELAY_CONTACT_TESTING", 75, 2),
    ],
    Department.TRD: [
        ("OHE_WIRE", "CONTACT_WIRE_ADJUSTMENT", 100, 3),
        ("INSULATOR", "INSULATOR_REPLACEMENT", 75, 2),
        ("ISOLATOR", "ISOLATOR_MAINTENANCE", 90, 3),
        ("CANTILEVER", "BRACKET_INSPECTION", 80, 2),
        ("AUTO_TENSIONER", "ATD_WEIGHT_CHECK", 60, 2),
    ],
}


TIGHT_N_CORRIDORS = 4  # corridors of a capacity-tight scenario

SYNTHETIC_CORRIDORS = [
    "CSTM-KYN", "KYN-PUN", "NDLS-GZB", "HWH-BWN", "MAS-AJJ",
    "SBC-JTJ", "ADI-BRC", "SEC-KZJ", "NGP-WR", "PNBE-MGS",
    "BPL-ET", "LKO-CNB"
]


# Crew pools and machines of the synthetic generators (P28). Fixed before the first run
# with them, not tuned to a result. Consecutive corridors are grouped in pairs
# (SYNTHETIC_CORRIDORS order); each pair has one depot per department and one machine
# of each kind, stabled on the pair's first corridor.
SYNTHETIC_CORRIDORS_PER_DEPOT = 2
SYNTHETIC_GANGS: Dict[Department, Tuple[int, int]] = {   # (gangs per depot, staff per gang)
    Department.ENGINEERING: (3, 6),
    Department.S_AND_T: (3, 2),
    Department.TRD: (2, 3),
}
SYNTHETIC_MACHINES: Dict[str, Tuple[str, Department, int]] = {  # kind -> (id prefix, department, buffer min)
    "TOWER_WAGON": ("TW", Department.TRD, 30),
    "TAMPING_MACHINE": ("TAMP", Department.ENGINEERING, 60),
    "BALLAST_CLEANING_MACHINE": ("BCM", Department.ENGINEERING, 60),
    "UTV": ("UTV", Department.ENGINEERING, 30),
}
# Which task types need which machine (by defect type in _TASK_TYPES); others need none.
SYNTHETIC_MACHINE_FOR_DEFECT: Dict[str, str] = {
    "POINT_CROSSING_TAMPING": "TAMPING_MACHINE",
    "BALLAST_CLEANING": "BALLAST_CLEANING_MACHINE",
    "RAIL_RENEWAL": "UTV",
    "CONTACT_WIRE_ADJUSTMENT": "TOWER_WAGON",
    "BRACKET_INSPECTION": "TOWER_WAGON",
}


def _depot_home(corridor: str, corridors: List[str]) -> str:
    """First corridor of the pair `corridor` belongs to (where its depot and machines are)."""
    i = corridors.index(corridor)
    return corridors[i - i % SYNTHETIC_CORRIDORS_PER_DEPOT]


def synthetic_machine_ids(defect_type: str, corridor: str, corridors: List[str]) -> List[str]:
    """Machines a synthetic task of this defect type on this corridor needs."""
    kind = SYNTHETIC_MACHINE_FOR_DEFECT.get(defect_type)
    if kind is None:
        return []
    return [f"{SYNTHETIC_MACHINES[kind][0]}-{_depot_home(corridor, corridors)}"]


def synthetic_resources(n_corridors: int) -> ResourcePools:
    """Crew pools and machines for the first n_corridors of SYNTHETIC_CORRIDORS (P28)."""
    corridors = SYNTHETIC_CORRIDORS[:n_corridors]
    pools, machines = [], []
    for g in range(0, len(corridors), SYNTHETIC_CORRIDORS_PER_DEPOT):
        group = corridors[g:g + SYNTHETIC_CORRIDORS_PER_DEPOT]
        home = group[0]
        for dept, (gangs, size) in SYNTHETIC_GANGS.items():
            code = {Department.ENGINEERING: "ENG", Department.S_AND_T: "SNT", Department.TRD: "TRD"}[dept]
            pools.append(CrewPool(
                pool_id=f"{code}-{home}", department=dept, depot=home.split("-")[0],
                corridor_ids=list(group), gangs=gangs, gang_size=size,
            ))
        for kind, (prefix, dept, buffer) in SYNTHETIC_MACHINES.items():
            machines.append(Machine(
                machine_id=f"{prefix}-{home}", machine_type=kind, department=dept,
                home_corridor_id=home, buffer_minutes=buffer,
            ))
    return ResourcePools(crew_pools=pools, machines=machines)


def generate_full_synthetic_resources() -> ResourcePools:
    """Crew pools and machines of the 200-task full dataset (all 12 corridors)."""
    return synthetic_resources(len(SYNTHETIC_CORRIDORS))


def generate_tight_scenario_resources() -> ResourcePools:
    """Crew pools and machines of a capacity-tight scenario (its 4 corridors)."""
    return synthetic_resources(TIGHT_N_CORRIDORS)


def generate_full_synthetic_dataset(seed: int = 42) -> Tuple[List[MaintenanceTask], List[BlockWindow], List[TrainMovement], List[GoodsForecast]]:
    """
    Generates a deterministic ~200 task realistic synthetic dataset across 12 corridors.
    """
    return generate_synthetic_scenario(seed=seed, n_tasks=200, n_corridors=len(SYNTHETIC_CORRIDORS))


def generate_synthetic_scenario(
    seed: int,
    n_tasks: int = 200,
    n_corridors: int = 12,
) -> Tuple[List[MaintenanceTask], List[BlockWindow], List[TrainMovement], List[GoodsForecast]]:
    """
    Generates one seeded synthetic scenario: n_tasks random tasks over the first
    n_corridors corridors of SYNTHETIC_CORRIDORS, each with 3 days of night/day
    block windows, premium/mail trains and goods forecasts.

    Each task sits at a random KM post between 10 and 250 and gets the matching
    SECTION_LENGTH_KM-long track section (KM010-020 to KM250-260). Block windows cover
    the whole corridor (no section limit).

    Uses a private random.Random(seed), so the result depends only on the arguments
    (no global random state is read or changed). With the defaults it produces the
    200-task full dataset (data/generated/full_dataset.json).
    """
    if not 1 <= n_corridors <= len(SYNTHETIC_CORRIDORS):
        raise ValueError(f"n_corridors must be between 1 and {len(SYNTHETIC_CORRIDORS)}, got {n_corridors}")
    if n_tasks < 1:
        raise ValueError(f"n_tasks must be at least 1, got {n_tasks}")

    rng = random.Random(seed)
    base_t = ist_datetime(2026, 9, 1)

    corridors = SYNTHETIC_CORRIDORS[:n_corridors]

    departments = [Department.ENGINEERING, Department.S_AND_T, Department.TRD]
    
    tasks: List[MaintenanceTask] = []
    block_windows: List[BlockWindow] = []
    train_movements: List[TrainMovement] = []
    goods_forecast: List[GoodsForecast] = []

    block_id_counter = 1
    for corr in corridors:
        for day in range(3):
            # Night window (Low density)
            block_windows.append(BlockWindow(
                block_id=f"BLK-GEN-{block_id_counter:03d}",
                corridor_id=corr,
                start_time=base_t + timedelta(days=day, hours=1),
                end_time=base_t + timedelta(days=day, hours=5),
                available_capacity=4,
                resource_capacity=12,
                safety_constraints=["POWER_BLOCK_AVAILABLE", "TRAFFIC_BLOCK_GRANTED"],
                permitted_departments=departments,
                traffic_density=TrafficDensity.LOW,
            ))
            block_id_counter += 1

            # Day window (High density)
            block_windows.append(BlockWindow(
                block_id=f"BLK-GEN-{block_id_counter:03d}",
                corridor_id=corr,
                start_time=base_t + timedelta(days=day, hours=11),
                end_time=base_t + timedelta(days=day, hours=14),
                available_capacity=2,
                resource_capacity=8,
                safety_constraints=["TRAFFIC_BLOCK_GRANTED"],
                permitted_departments=[Department.ENGINEERING, Department.S_AND_T],
                traffic_density=TrafficDensity.HIGH,
            ))
            block_id_counter += 1

    train_counter = 1
    for corr in corridors:
        for day in range(3):
            train_movements.append(TrainMovement(
                train_id=f"TRN-{train_counter:04d}",
                corridor_id=corr,
                train_type=TrainType.VANDE_BHARAT if train_counter % 2 == 0 else TrainType.RAJDHANI_EXPRESS,
                direction=Direction.DOWN if train_counter % 2 == 0 else Direction.UP,
                start_time=base_t + timedelta(days=day, hours=11, minutes=30),
                end_time=base_t + timedelta(days=day, hours=12, minutes=30),
                operational_priority=1,
                disruption_penalty=750.0,
            ))
            train_counter += 1

            train_movements.append(TrainMovement(
                train_id=f"TRN-{train_counter:04d}",
                corridor_id=corr,
                train_type=TrainType.MAIL_EXPRESS,
                direction=Direction.UP,
                start_time=base_t + timedelta(days=day, hours=7),
                end_time=base_t + timedelta(days=day, hours=8, minutes=30),
                operational_priority=2,
                disruption_penalty=200.0,
            ))
            train_counter += 1

    for corr in corridors:
        for day in range(3):
            goods_forecast.append(GoodsForecast(
                corridor_id=corr,
                time_window=f"DAY_{day}_NIGHT",
                start_time=base_t + timedelta(days=day, hours=0),
                end_time=base_t + timedelta(days=day, hours=6),
                expected_goods_trains=rng.randint(1, 3),
                probability=0.7,
                traffic_density=TrafficDensity.LOW,
            ))
            goods_forecast.append(GoodsForecast(
                corridor_id=corr,
                time_window=f"DAY_{day}_PEAK",
                start_time=base_t + timedelta(days=day, hours=9),
                end_time=base_t + timedelta(days=day, hours=17),
                expected_goods_trains=rng.randint(4, 9),
                probability=0.9,
                traffic_density=TrafficDensity.HIGH,
            ))

    severities = [Severity.CRITICAL] * 15 + [Severity.MAJOR] * 35 + [Severity.MINOR] * 30 + [Severity.ROUTINE] * 20

    task_types = _TASK_TYPES

    for i in range(1, n_tasks + 1):
        dept = rng.choice(departments)
        corr = rng.choice(corridors)
        sev = rng.choice(severities)
        asset_type, defect_type, dur_base, crew_base = rng.choice(task_types[dept])

        if sev == Severity.CRITICAL:
            crit = rng.uniform(85.0, 98.0)
            safety = rng.uniform(85.0, 99.0)
            overdue = rng.randint(4, 15)
        elif sev == Severity.MAJOR:
            crit = rng.uniform(65.0, 84.0)
            safety = rng.uniform(60.0, 80.0)
            overdue = rng.randint(1, 6)
        elif sev == Severity.MINOR:
            crit = rng.uniform(40.0, 64.0)
            safety = rng.uniform(35.0, 55.0)
            overdue = rng.randint(0, 3)
        else:
            crit = rng.uniform(20.0, 39.0)
            safety = rng.uniform(15.0, 30.0)
            overdue = 0

        # Same random draws, in the same order, as when the KM post was drawn inline.
        km = rng.randint(10, 250)
        km_sub = rng.randint(0, 9)
        duration = dur_base + rng.choice([-15, 0, 15])
        deadline = base_t + timedelta(days=rng.randint(2, 5))
        traffic = round(rng.uniform(40.0, 95.0), 1)
        # Overdue days must agree with the deadline (MAX_DAYS_PAST_DUE). The severity
        # range above is drawn first and then capped, so the random stream (and every
        # other field of every task) is the same as before the cap was added.
        overdue = min(overdue, max_overdue_days(sev, deadline, base_t))

        tasks.append(MaintenanceTask(
            task_id=f"TASK-GEN-{i:04d}",
            department=dept,
            asset_id=f"AST-{corr[:3]}-{i:03d}",
            asset_type=asset_type,
            corridor_id=corr,
            location=f"KM {km}/{km_sub}",
            section_id=section_for_km(corr, km),
            defect_type=defect_type,
            severity=sev,
            criticality=round(crit, 1),
            safety_risk=round(safety, 1),
            overdue_days=overdue,
            estimated_duration_min=duration,
            crew_required=crew_base,
            resource_requirements=synthetic_machine_ids(defect_type, corr, corridors),
            earliest_start=base_t,
            deadline=deadline,
            traffic_criticality=traffic,
        ))

    return tasks, block_windows, train_movements, goods_forecast


def generate_tight_scenario(
    seed: int,
) -> Tuple[List[MaintenanceTask], List[BlockWindow], List[TrainMovement], List[GoodsForecast]]:
    """
    One seeded capacity-tight scenario (synthetic data): a week of block windows on 4
    corridors with more requested work than the crews can do in them.

    - Horizon: 7 days from Tue 1 Sep 2026. Every corridor has a night possession every
      night; its length is drawn per corridor (2.5-4.5 h). A few 2 h day windows
      (Engineering and S&T only, no power block) are added on random corridors and days.
    - Demand: tasks are added until their crew-hours (duration x crew) reach a target
      drawn from DEMAND_RATIO_RANGE times the crew-hours the windows offer (length x
      crew capacity), so roughly a third of the work cannot be done this week.
    - Every task has a ready-from day and a complete-by day inside the week; window
      lengths depend on severity, and overdue_days agree with the deadline
      (MAX_DAYS_PAST_DUE).
    - About SHARED_SECTION_SHARE of the tasks share a 10 km track section with another
      department's task in the same week (2 or 3 departments per section); every other
      task is alone in its section. The tasks in one section each have their own
      ready and complete-by days, but all of them can be done on one common day
      (otherwise they could not share a possession at all).
    - A few precedence pairs and incompatible pairs, taken from the shared sections.
    - Lines (P29): corridors are double-line. Each corridor's night possession is on one
      line: UP and DN on alternate nights, and on one drawn night a full traffic block
      on BOTH lines. Day windows are on a drawn line. Each corridor draws whether its OHE
      is common (OHE_COMMON_SHARE). Each work site draws a line (UP or DN); its TRD work
      takes BOTH lines where the OHE is common (a power block). A site's anchor day is a
      night whose block covers every line its work needs, so its tasks can share it.

    The P26 parameters were fixed before the first benchmark run on this family and
    were not changed after looking at its results; the P29 line parameters were fixed
    before the first run with lines. Uses a private random.Random(seed); global random
    state is not touched.
    """
    # ---------------- Parameters (fixed before the first run) ----------------
    N_DAYS = 7                                   # horizon length in days
    N_CORRIDORS = TIGHT_N_CORRIDORS              # first 4 of SYNTHETIC_CORRIDORS
    NIGHT_START = (0, 30)                        # night possessions start at 00:30
    NIGHT_LENGTH_CHOICES_H = (2.5, 3.0, 3.5, 4.0, 4.5)  # drawn once per corridor
    NIGHT_CREW_CHOICES = (4, 5, 6)               # crew capacity, drawn once per corridor
    NIGHT_SLOTS = 6                              # task slots per night (crew-time binds first)
    N_DAY_WINDOWS_RANGE = (2, 4)                 # day windows in the whole scenario
    DAY_WINDOW = ((13, 0), 2.0)                  # day windows: 13:00, 2 h
    DAY_WINDOW_CREW = 4                          # crew capacity of a day window
    DAY_WINDOW_SLOTS = 2                         # task slots of a day window
    DEMAND_RATIO_RANGE = (1.4, 1.6)              # target requested / offered crew-hours
    SHARED_SECTION_SHARE = 0.30                  # share of tasks in a multi-department section
    SHARED_GROUP_SIZES = (2, 3)                  # departments per shared section
    N_PRECEDENCE_PAIRS_RANGE = (2, 4)            # "A before B" pairs (same section)
    N_INCOMPATIBLE_PAIRS_RANGE = (2, 4)          # "not in the same block" pairs (same section)
    KM_RANGE = (10, 600)                         # KM posts; 59 sections of 10 km per corridor
    SEVERITY_WEIGHTS = {Severity.CRITICAL: 15, Severity.MAJOR: 35, Severity.MINOR: 30, Severity.ROUTINE: 20}
    WINDOW_DAYS = {                              # ready-to-deadline length in days (inclusive)
        Severity.CRITICAL: (1, 3),
        Severity.MAJOR: (2, 5),
        Severity.MINOR: (3, 7),
        Severity.ROUTINE: (4, 7),
    }
    OVERDUE_RANGE = {                            # drawn, then capped by MAX_DAYS_PAST_DUE
        Severity.CRITICAL: (2, 6),
        Severity.MAJOR: (0, 6),
        Severity.MINOR: (0, 3),
        Severity.ROUTINE: (0, 0),
    }
    SCORE_RANGES = {                             # (criticality, safety risk) ranges
        Severity.CRITICAL: ((85.0, 98.0), (85.0, 99.0)),
        Severity.MAJOR: ((65.0, 84.0), (60.0, 80.0)),
        Severity.MINOR: ((40.0, 64.0), (35.0, 55.0)),
        Severity.ROUTINE: ((20.0, 39.0), (15.0, 30.0)),
    }
    DURATION_JITTER_MIN = (-15, 0, 15)
    # P29 lines (fixed before the first run with lines)
    OHE_COMMON_SHARE = 0.5                       # chance a corridor's OHE is common to both lines
    NIGHT_LINES = (Line.UP, Line.DN)             # alternate by night; one drawn night is BOTH
    DAY_WINDOW_LINES = (Line.UP, Line.DN)        # drawn per day window
    SITE_LINES = (Line.UP, Line.DN)              # drawn per work site
    # ---------------------------------------------------------------------------

    rng = random.Random(seed)
    base_t = ist_datetime(2026, 9, 1)
    corridors = SYNTHETIC_CORRIDORS[:N_CORRIDORS]
    departments = [Department.ENGINEERING, Department.S_AND_T, Department.TRD]

    def at(day: int, hour: int, minute: int = 0) -> datetime:
        return base_t + timedelta(days=day, hours=hour, minutes=minute)

    # ---- Block windows ----
    night_minutes = {c: int(rng.choice(NIGHT_LENGTH_CHOICES_H) * 60) for c in corridors}
    night_crew = {c: rng.choice(NIGHT_CREW_CHOICES) for c in corridors}
    ohe_common = {c: rng.random() < OHE_COMMON_SHARE for c in corridors}
    both_night = {c: rng.randrange(N_DAYS) for c in corridors}

    def night_line(corr: str, day: int) -> Line:
        return Line.BOTH if day == both_night[corr] else NIGHT_LINES[day % len(NIGHT_LINES)]

    block_windows: List[BlockWindow] = []
    for ci, corr in enumerate(corridors):
        for day in range(N_DAYS):
            start = at(day, *NIGHT_START)
            block_windows.append(BlockWindow(
                block_id=f"BLK-T{ci + 1}-NIGHT-{day + 1:02d}",
                corridor_id=corr,
                line=night_line(corr, day),
                start_time=start,
                end_time=start + timedelta(minutes=night_minutes[corr]),
                available_capacity=NIGHT_SLOTS,
                resource_capacity=night_crew[corr],
                safety_constraints=["POWER_BLOCK_AVAILABLE", "TRAFFIC_BLOCK_GRANTED"],
                permitted_departments=list(departments),
                traffic_density=TrafficDensity.LOW,
            ))
    day_slots = [(ci, day) for ci in range(N_CORRIDORS) for day in range(N_DAYS)]
    (dh, dm), day_len_h = DAY_WINDOW
    for ci, day in sorted(rng.sample(day_slots, rng.randint(*N_DAY_WINDOWS_RANGE))):
        start = at(day, dh, dm)
        block_windows.append(BlockWindow(
            block_id=f"BLK-T{ci + 1}-DAY-{day + 1:02d}",
            corridor_id=corridors[ci],
            line=rng.choice(DAY_WINDOW_LINES),
            start_time=start,
            end_time=start + timedelta(hours=day_len_h),
            available_capacity=DAY_WINDOW_SLOTS,
            resource_capacity=DAY_WINDOW_CREW,
            safety_constraints=["TRAFFIC_BLOCK_GRANTED"],
            permitted_departments=[Department.ENGINEERING, Department.S_AND_T],
            traffic_density=TrafficDensity.MEDIUM,
        ))

    # ---- Trains: none at night; a premium train outside the day windows, a mail
    # express in the morning and a passenger train through the day-window time. ----
    train_movements: List[TrainMovement] = []
    for ci, corr in enumerate(corridors):
        for day in range(N_DAYS):
            for code, ttype, direction, (h, m), minutes, prio, penalty in (
                ("MEX", TrainType.MAIL_EXPRESS, Direction.UP, (6, 15), 45, 2, 300.0),
                ("VB", TrainType.VANDE_BHARAT, Direction.DOWN, (11, 0), 45, 1, 900.0),
                ("PAS", TrainType.PASSENGER, Direction.UP, (14, 0), 40, 3, 150.0),
                ("RAJ", TrainType.RAJDHANI_EXPRESS, Direction.DOWN, (17, 30), 45, 1, 800.0),
            ):
                start = at(day, h, m)
                train_movements.append(TrainMovement(
                    train_id=f"TRN-T{ci + 1}-{code}-D{day + 1}",
                    corridor_id=corr,
                    train_type=ttype,
                    direction=direction,
                    start_time=start,
                    end_time=start + timedelta(minutes=minutes),
                    operational_priority=prio,
                    disruption_penalty=penalty,
                ))

    goods_forecast: List[GoodsForecast] = []
    for corr in corridors:
        for day in range(N_DAYS):
            goods_forecast.append(GoodsForecast(
                corridor_id=corr,
                time_window=f"D{day + 1}_NIGHT_00_06",
                start_time=at(day, 0),
                end_time=at(day, 6),
                expected_goods_trains=rng.randint(1, 3),
                probability=0.7,
                traffic_density=TrafficDensity.LOW,
            ))
            goods_forecast.append(GoodsForecast(
                corridor_id=corr,
                time_window=f"D{day + 1}_DAY_09_17",
                start_time=at(day, 9),
                end_time=at(day, 17),
                expected_goods_trains=rng.randint(4, 9),
                probability=0.9,
                traffic_density=TrafficDensity.HIGH,
            ))

    # ---- Tasks ----
    target_crew_hours = rng.uniform(*DEMAND_RATIO_RANGE) * crew_hours_capacity(block_windows)
    # A new site is a shared section with probability p, else a single task. With mean
    # group size g, the expected share of tasks in shared sections is p*g / (p*g + 1 - p).
    g = sum(SHARED_GROUP_SIZES) / len(SHARED_GROUP_SIZES)
    p_group = SHARED_SECTION_SHARE / (g - SHARED_SECTION_SHARE * (g - 1))
    severities = [s for s, w in SEVERITY_WEIGHTS.items() for _ in range(w)]
    lo_section, hi_section = KM_RANGE[0] // 10, KM_RANGE[1] // 10
    free_sections = [(c, s) for c in corridors for s in range(lo_section, hi_section)]
    rng.shuffle(free_sections)

    def window(sev: Severity, anchor: int) -> Tuple[int, int]:
        """Ready day and complete-by day (inclusive) of a task whose window contains `anchor`."""
        length = rng.randint(*WINDOW_DAYS[sev])
        ready = rng.randint(max(0, anchor - length + 1), min(anchor, N_DAYS - length))
        return ready, ready + length - 1

    def make_task(index: int, dept: Department, corr: str, section: int, anchor: int, line: Line) -> MaintenanceTask:
        sev = rng.choice(severities)
        asset_type, defect_type, dur_base, crew = rng.choice(_TASK_TYPES[dept])
        (c_lo, c_hi), (s_lo, s_hi) = SCORE_RANGES[sev]
        km = section * 10 + rng.randint(0, 9)
        # Crews plan a job to fit the corridor's standard night possession.
        duration = min(dur_base + rng.choice(DURATION_JITTER_MIN), night_minutes[corr])
        ready_day, due_day = window(sev, anchor)
        deadline = at(due_day, 23, 59)
        o_lo, o_hi = OVERDUE_RANGE[sev]
        o_hi = min(o_hi, max_overdue_days(sev, deadline, base_t))
        overdue = rng.randint(min(o_lo, o_hi), o_hi)
        return MaintenanceTask(
            task_id=f"TASK-T-{index:04d}",
            department=dept,
            asset_id=f"AST-{corr[:3]}-{index:04d}",
            asset_type=asset_type,
            corridor_id=corr,
            location=f"KM {km}/{rng.randint(0, 9)}",
            section_id=section_for_km(corr, km),
            line=line,
            defect_type=defect_type,
            severity=sev,
            criticality=round(rng.uniform(c_lo, c_hi), 1),
            safety_risk=round(rng.uniform(s_lo, s_hi), 1),
            overdue_days=overdue,
            estimated_duration_min=duration,
            crew_required=crew,
            resource_requirements=synthetic_machine_ids(defect_type, corr, corridors),
            earliest_start=at(ready_day, 0),
            deadline=deadline,
            traffic_criticality=round(rng.uniform(40.0, 95.0), 1),
        )

    tasks: List[MaintenanceTask] = []
    groups: List[List[MaintenanceTask]] = []
    demand = 0.0
    while free_sections:
        corr, section = free_sections.pop()
        size = rng.choice(SHARED_GROUP_SIZES) if rng.random() < p_group else 1
        site_depts = rng.sample(departments, size)
        site_line = rng.choice(SITE_LINES)
        lines = [power_block_line(d, site_line, ohe_common[corr]) for d in site_depts]
        # The anchor is a night whose block covers every line the site's work needs.
        nights = [d for d in range(N_DAYS) if all(block_covers(night_line(corr, d), ln) for ln in lines)]
        anchor = rng.choice(nights)
        site = [
            make_task(len(tasks) + k + 1, dept, corr, section, anchor, line)
            for k, (dept, line) in enumerate(zip(site_depts, lines))
        ]
        site_hours = crew_hours(site)
        if demand + site_hours > target_crew_hours:
            break
        tasks.extend(site)
        demand += site_hours
        if size > 1:
            groups.append(site)

    # ---- Precedence and incompatible pairs, from distinct shared sections ----
    rng.shuffle(groups)
    n_prec = rng.randint(*N_PRECEDENCE_PAIRS_RANGE)
    n_incomp = rng.randint(*N_INCOMPATIBLE_PAIRS_RANGE)
    for site in groups[:n_prec]:
        first, then = sorted(rng.sample(site, 2), key=lambda t: (t.earliest_start, t.task_id))
        then.precedence = [first.task_id]
    for site in groups[n_prec:n_prec + n_incomp]:
        a, b = rng.sample(site, 2)
        a.incompatible_tasks = [b.task_id]
        b.incompatible_tasks = [a.task_id]

    return tasks, block_windows, train_movements, goods_forecast
