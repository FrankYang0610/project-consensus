from teachers.management.sync_plans import TeacherPlanCommand
from teachers.services.teacher_departments import load_department_source, synchronize_departments


class Command(TeacherPlanCommand):
    help = "Preview/apply reviewed department-only corrections; preserves teacher UUID/name/email and courses."
    summary = "{teacher_updated} departments updated; {teacher_unchanged} unchanged"

    def sync(self, path, database, reviewed):
        return synchronize_departments(load_department_source(path), database=database, reviewed_plan=reviewed)
