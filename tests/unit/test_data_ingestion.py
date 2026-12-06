"""
Unit tests for Data Ingestion, CSV Parsing, Cleaning, and Export Services.
"""

from app.services.data_ingestion_service import DataIngestionService
from app.services.export_service import ExportService
from app.domain.enums import Department, Severity, TrainType


def test_clean_and_parse_tasks_valid_csv():
    service = DataIngestionService()
    template_csv = service.get_sample_csv_template("tasks")
    tasks, report = service.clean_and_parse_tasks(template_csv)

    assert len(tasks) == 7
    assert report.total_rows == 7
    assert report.valid_rows == 7
    assert report.rejected_count == 0
    assert tasks[0].task_id == "TASK-ENG-101"
    assert tasks[0].department == Department.ENGINEERING
    assert tasks[0].severity == Severity.CRITICAL


def test_clean_and_parse_tasks_messy_headers_and_synonyms():
    service = DataIngestionService()
    messy_csv = (
        "id,dept,equipment,route,loc,fault,urgency,criticality_score,risk,overdue,duration,manpower,from_time,due_date\n"
        "T-01,P-Way,Turnout,KYN-PUN,KM 45,Rail Fracture,P1,95,90,4,180,8,01/09/2026 02:00,02/09/2026 06:00\n"
        "T-02,OHE,Cantilever,KYN-PUN,KM 46,Flashover,P2,75,70,0,120,4,01-09-2026 03:00,03-09-2026 12:00\n"
    )
    tasks, report = service.clean_and_parse_tasks(messy_csv)

    assert len(tasks) == 2
    assert report.valid_rows == 2
    assert tasks[0].task_id == "T-01"
    assert tasks[0].department == Department.ENGINEERING
    assert tasks[0].severity == Severity.CRITICAL
    assert tasks[1].department == Department.TRD
    assert tasks[1].severity == Severity.MAJOR


def test_clean_and_parse_tasks_cycle_detection():
    service = DataIngestionService()
    cyclic_csv = (
        "Task ID,Department,Corridor,Precedence\n"
        "TASK-A,ENG,KYN-PUN,TASK-B\n"
        "TASK-B,ENG,KYN-PUN,TASK-A\n"
    )
    tasks, report = service.clean_and_parse_tasks(cyclic_csv)

    assert len(tasks) == 2
    # Cycle should be detected and broken
    assert any("Cyclic dependency detected" in w.get("message", "") for w in report.warnings)


def test_clean_and_parse_blocks_template():
    service = DataIngestionService()
    template_csv = service.get_sample_csv_template("blocks")
    blocks, report = service.clean_and_parse_blocks(template_csv)

    assert len(blocks) == 5
    assert report.valid_rows == 5
    assert blocks[0].block_id == "BLK-KP-NIGHT-01"
    assert blocks[0].available_capacity == 4
    assert Department.ENGINEERING in blocks[0].permitted_departments
    assert Department.TRD in blocks[0].permitted_departments


def test_clean_and_parse_trains_template():
    service = DataIngestionService()
    template_csv = service.get_sample_csv_template("trains")
    trains, report = service.clean_and_parse_trains(template_csv)

    assert len(trains) == 5
    assert report.valid_rows == 5
    assert trains[1].train_type == TrainType.VANDE_BHARAT
    assert trains[1].operational_priority == 1


# P28: crew pools and named machines ---------------------------------------------------


def test_parse_crew_pools_and_machines_templates():
    service = DataIngestionService()
    pools, pool_report = service.clean_and_parse_crew_pools(service.get_sample_csv_template("crew_pools"))
    machines, machine_report = service.clean_and_parse_machines(service.get_sample_csv_template("machines"))
    assert pool_report.rejected_count == machine_report.rejected_count == 0
    snt = next(p for p in pools if p.pool_id == "SNT-KYN")
    assert snt.department == Department.S_AND_T and snt.corridor_ids == ["CSTM-KYN", "KYN-PUN"]
    assert (snt.gangs, snt.gang_size) == (4, 3)
    wagon = next(m for m in machines if m.machine_id == "TW-KYN-01")
    assert wagon.machine_type == "TOWER_WAGON" and wagon.home_corridor_id == "KYN-PUN" and wagon.buffer_minutes == 30
    # The tasks template has a Machines column but names no machine, so the sample upload
    # works whatever machine list the workspace has (fixture, full dataset or uploaded).
    tasks, _ = service.clean_and_parse_tasks(service.get_sample_csv_template("tasks"))
    assert service.get_sample_csv_template("tasks").splitlines()[0].endswith(",Machines")
    assert all(t.resource_requirements == [] for t in tasks)
    assert service.task_machine_errors(tasks, None) == []


def test_bad_resource_rows_are_rejected_not_guessed():
    service = DataIngestionService()
    pools, report = service.clean_and_parse_crew_pools(
        "Pool ID,Department,Depot,Corridors,Gangs,Gang Size\n"
        "P1,TRD,KALYAN,,2,3\n"          # no corridors
        "P2,TRD,KALYAN,KYN-PUN,0,3\n"   # no gangs
        "P3,TRD,KALYAN,KYN-PUN,2,\n"    # no gang size
        "P4,ENGINEERING,THANE,CSTM-KYN,2,6\n"
        "P4,ENGINEERING,THANE,KYN-PUN,2,6\n"  # duplicate id
    )
    assert [p.pool_id for p in pools] == ["P4"] and report.rejected_count == 4
    machines, report = service.clean_and_parse_machines(
        "Machine ID,Machine Type,Department,Home Corridor,Buffer (min)\n"
        ",TOWER_WAGON,TRD,KYN-PUN,30\n"
        "UTV-1,UTV,ENGINEERING,,30\n"
        "TW-1,Tower Wagon,TRD,KYN-PUN,\n"
    )
    assert [m.machine_id for m in machines] == ["TW-1"] and report.rejected_count == 2
    assert machines[0].machine_type == "TOWER_WAGON" and machines[0].buffer_minutes == 0
    assert report.auto_corrected_count == 1


def test_unknown_machine_names_are_reported_per_task():
    from app.domain.models import Machine, ResourcePools

    service = DataIngestionService()
    tasks, _ = service.clean_and_parse_tasks(
        "Task ID,Department,Corridor,Location,Severity,Duration (min),Crew,Machines\n"
        "T-1,TRD,KYN-PUN,KM 5/1,MAJOR,60,2,TW-1;TW-9\n"
        "T-2,TRD,KYN-PUN,KM 6/1,MAJOR,60,2,\n"
    )
    assert tasks[0].resource_requirements == ["TW-1", "TW-9"]
    known = ResourcePools(machines=[Machine(machine_id="TW-1", machine_type="TOWER_WAGON", home_corridor_id="KYN-PUN")])
    errors = service.task_machine_errors(tasks, known)
    assert len(errors) == 1 and "T-1" in errors[0] and "'TW-9'" in errors[0] and "TW-1" in errors[0]
    none_loaded = service.task_machine_errors(tasks, None)
    assert len(none_loaded) == 1 and "no machine list" in none_loaded[0]


def test_line_column_for_tasks_and_blocks():
    """P29: an optional Line column (UP, DN, BOTH); blank = unknown for a task (any block)
    and BOTH for a block (a corridor-level block); anything else is a warning."""
    from app.domain.enums import Line

    service = DataIngestionService()
    tasks, report = service.clean_and_parse_tasks(
        "Task ID,Department,Corridor,Line\n"
        "T-UP,ENG,KYN-PUN,UP\n"
        "T-DN,ENG,KYN-PUN,Down\n"
        "T-BOTH,TRD,KYN-PUN,both\n"
        "T-NONE,ENG,KYN-PUN,\n"
        "T-BAD,ENG,KYN-PUN,MIDDLE\n"
    )
    assert [t.line for t in tasks] == [Line.UP, Line.DN, Line.BOTH, None, None]
    assert any("MIDDLE" in w.get("message", "") for w in report.warnings)

    blocks, report = service.clean_and_parse_blocks(
        "Block ID,Corridor,Start Time,End Time,Line\n"
        "B-UP,KYN-PUN,2026-09-01 01:00,2026-09-01 04:00,UP\n"
        "B-ANY,KYN-PUN,2026-09-01 01:00,2026-09-01 04:00,\n"
        "B-BAD,KYN-PUN,2026-09-01 01:00,2026-09-01 04:00,X\n"
    )
    assert [b.line for b in blocks] == [Line.UP, Line.BOTH, Line.BOTH]
    assert any("'X'" in w.get("message", "") for w in report.warnings)
    # Without the column every block is on BOTH, as before P29.
    template, _ = service.clean_and_parse_blocks(service.get_sample_csv_template("blocks"))
    assert {b.line for b in template} == {Line.BOTH}
