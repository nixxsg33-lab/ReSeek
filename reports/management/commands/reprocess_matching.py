from django.core.management.base import BaseCommand
from reports.models import Report
from reports.services import reject_incompatible_report_matches
from ai_matching.matching.pipeline import process_report_for_matches

class Command(BaseCommand):
    help = 'Generate/reuse embeddings and process all currently open reports for potential matches.'
    def handle(self, *args, **options):
        rejected = reject_incompatible_report_matches()
        for match_id, lost_name, found_name in rejected:
            self.stdout.write(
                f"Rejected match {match_id}: lost '{lost_name}' / found '{found_name}'"
            )
        total = 0
        for report in Report.objects.filter(status='open').order_by('created_at'):
            matches = process_report_for_matches(report)
            total += len(matches)
            self.stdout.write(f'Report {report.pk}: {len(matches)} potential match(es)')
        self.stdout.write(self.style.SUCCESS(f'Finished. {total} match record(s) processed.'))
