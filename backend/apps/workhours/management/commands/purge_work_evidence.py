from apps.core.jobs import TrackedCommand
from apps.workhours.services import purge_evidence


class Command(TrackedCommand):
    help = ("Delete the photos and wipe the coordinates of work-hour presses older than the retention period (default 90 days, set on the schedule page). "
            "The times and the inside/outside flags stay. Safe to repeat. Schedule once a day (docs/SCHEDULER.md).")
    job_name = "purge_work_evidence"

    def run_job(self, run, *args, **options):
        run.processed = purge_evidence()
        self.stdout.write(f"wiped: {run.processed}")
