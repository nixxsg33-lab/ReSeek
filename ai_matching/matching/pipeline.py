
import logging

from django.db import transaction

from reports.models import Report, PotentialMatch
from reports.services import create_match_notifications
from reports.item_names import reports_compatible
from ai_matching.matching.embedding_service import (
    generate_report_embeddings,
    load_vectors,
)
from ai_matching.matching.matching_engine import compare_report_data


logger = logging.getLogger(__name__)


def ensure_embeddings(report):
    """Load existing embeddings or generate missing embeddings."""

    text, images = load_vectors(report)

    expected_images = report.photos.count()

    if text is None or len(images) < expected_images:
        generate_report_embeddings(report)
        text, images = load_vectors(report)

    return text, images


@transaction.atomic
def process_report_for_matches(report):
    """
    Generate/reuse embeddings and persist qualifying Lost↔Found matches.

    Matches that no longer qualify are hidden without deleting their data.
    """

    if report.status != Report.Status.OPEN:
        return []

    # Find reports of the opposite type belonging to other users.
    if report.kind == Report.Kind.LOST:
        lost_reports = [report]
        found_reports = Report.objects.filter(
            kind=Report.Kind.FOUND,
            status=Report.Status.OPEN,
        ).exclude(
            owner_id=report.owner_id
        )

    elif report.kind == Report.Kind.FOUND:
        lost_reports = Report.objects.filter(
            kind=Report.Kind.LOST,
            status=Report.Status.OPEN,
        ).exclude(
            owner_id=report.owner_id
        )

        found_reports = [report]

    else:
        logger.warning(
            "Unknown report kind for report %s: %s",
            report.pk,
            report.kind,
        )
        return []

    pairs = [
        (lost, found)
        for lost in lost_reports
        for found in found_reports
        if lost.pk != found.pk and lost.owner_id != found.owner_id
    ]

    existing_statuses = {
        (match.lost_report_id, match.found_report_id): match.status
        for match in PotentialMatch.objects.filter(
            lost_report_id__in={lost.pk for lost, _ in pairs},
            found_report_id__in={found.pk for _, found in pairs},
        ).only('lost_report_id', 'found_report_id', 'status')
    }

    compatible_pairs = []
    for lost, found in pairs:
        pair_key = (lost.pk, found.pk)
        if existing_statuses.get(pair_key) == 'rejected':
            continue
        if reports_compatible(lost, found):
            compatible_pairs.append((lost, found))
        else:
            if pair_key in existing_statuses:
                PotentialMatch.objects.filter(
                    lost_report=lost,
                    found_report=found,
                ).update(status='rejected')
                existing_statuses[pair_key] = 'rejected'

    if not compatible_pairs:
        return []

    try:
        current_text, current_images = ensure_embeddings(report)
    except Exception:
        logger.exception(
            "Embedding generation failed for report %s",
            report.pk,
        )
        return []

    saved = []

    # Compare every eligible Lost/Found pair.
    for lost, found in compatible_pairs:
        try:
            if lost.pk == report.pk:
                lost_text, lost_images = current_text, current_images
            else:
                lost_text, lost_images = ensure_embeddings(lost)

            if found.pk == report.pk:
                found_text, found_images = current_text, current_images
            else:
                found_text, found_images = ensure_embeddings(found)

            result = compare_report_data(
                lost,
                found,
                lost_text,
                found_text,
                lost_images,
                found_images,
            )

            if result["status"] != "potential_match":
                PotentialMatch.objects.filter(
                    lost_report=lost,
                    found_report=found,
                ).update(status=result["status"])
                continue

            obj, created = PotentialMatch.objects.update_or_create(
                lost_report=lost,
                found_report=found,
                defaults={
                    "similarity_score": result["final_score"],
                    "individual_scores": result["individual_scores"],
                    "matched_details": result["matched_details"],
                    "conflicting_details": result["conflicting_details"],
                    "missing_details": result["missing_details"],
                    "warnings": result["warnings"],
                    "status": result["status"],
                },
            )

            if created:
                create_match_notifications(obj)

            saved.append(obj)
            logger.info(
                "%s potential match: Lost %s / Found %s / Score %.4f",
                "Created" if created else "Updated",
                lost.pk,
                found.pk,
                result["final_score"],
            )

        except Exception:
            logger.exception(
                "Could not compare report pair %s/%s",
                lost.pk,
                found.pk,
            )

    return saved
