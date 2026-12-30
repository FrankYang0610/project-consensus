from teachers.management.sync_plans import TeacherPlanCommand
from teachers.services.teacher_source import load_teacher_source
from teachers.services.teacher_sync import synchronize_teachers


class Command(TeacherPlanCommand):
    help = "Preview or apply a reviewed teacher release; never creates or deletes teachers."
    source_help = "Immutable teacher manifest, version 1."
    summary = (
        "{teacher_updated} existing teachers, {fields_updated} fields; "
        "{deferred_records} unresolved source records, {field_conflicts} field conflicts"
    )

    def sync(self, path, database, reviewed):
        return synchronize_teachers(load_teacher_source(path), database=database, reviewed_plan=reviewed)
