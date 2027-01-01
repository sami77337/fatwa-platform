"""Default-off same-case source reopen for an exact current audio lesson.

A lesson binds recording bytes, not transcript text. Only the latest independently
reviewed recording transcript's explicit searchable segments can be projected.
"""

from contextlib import contextmanager
from hashlib import sha256

from django.apps import apps
from django.conf import settings
from django.utils import timezone

from apps.casework import services as cases
from apps.casework_web.access import RequestDirectory
from apps.data_privacy import integration as privacy
from apps.platform_recovery.integration import mutation_context

from . import services
from .models import LessonVersion


def available():
    return (
        getattr(settings, "FATWA_LESSON_RESEARCH_ENABLED", False) is True
        and getattr(settings, "FATWA_CANONICAL_SEARCH_ENABLED", False) is True
        and getattr(settings, "FATWA_PUBLIC_ANSWER_MEDIA_ENABLED", False) is True
        and apps.is_installed("apps.canonical_search")
        and apps.is_installed("apps.public_answer_media")
    )


def _enabled(provider):
    services._enabled()
    configured = getattr(settings, "FATWA_CASEWORK_IDENTITY_PROVIDER", None)
    if (
        not available()
        or configured is None
        or not (
            provider is configured
            or (type(provider) is RequestDirectory and provider._provider is configured)
        )
    ):
        raise cases.CaseConflict("lesson_research_unavailable")


def _lesson_pin(case_id, version_id):
    # Exact current row and source identity only, not graph traversal. Can be
    # checked by the final session guard outside the earlier domain lock.
    row = (
        LessonVersion.objects.filter(pk=version_id, lesson__series__case_id=case_id)
        .values_list(
            "pk",
            "lesson_id",
            "number",
            "sha256",
            "canonical_payload",
            "title",
            "category_id",
            "category__sha256",
            "series_version_id",
            "series_version__sha256",
            "source_part_id",
            "source_snapshot",
        )
        .first()
    )
    if row is None:
        return None
    latest = (
        LessonVersion.objects.filter(lesson_id=row[1])
        .order_by("-number")
        .values_list("pk", "sha256")
        .first()
    )
    return row, latest, services._same_case_lesson_metadata_pin(case_id, version_id)


@mutation_context
@contextmanager
def projection(*, lesson_version_id, lesson_sha256, **common):
    _enabled(common["provider"])
    from apps.canonical_search import policy
    from apps.canonical_search import services as search
    from apps.public_answer_media.models import RecordingTranscript
    from apps.public_answer_media.services import MAX_SEGMENTS, _verify
    from apps.research_library.services import identity_snapshot

    provider = common["provider"]
    with privacy.projection() as privacy_guard:
        # Existing graph-first lock order; never traverse any related case for
        # content, and never grant a case or recording permission from metadata.
        with services._scope(
            common["subject_id"],
            provider,
            common["synthetic_fixtures_only"],
            [common["case_id"]],
            projection=True,
            privacy_search=True,
        ) as (locked, guard):
            case = locked[services._uuid(common["case_id"])]
            identity = identity_snapshot(provider)
            version = (
                LessonVersion.objects.select_related(
                    "lesson__series", "series_version", "category", "source_part__manifest__answer"
                )
                .filter(pk=services._uuid(lesson_version_id), lesson__series__case=case)
                .first()
            )
            if (
                version is None
                or services._latest(LessonVersion, "lesson", version.lesson).pk != version.pk
                or version.sha256 != lesson_sha256
                or version.source_part_id is None
                or version.source_part.kind != "AUDIO"
            ):
                raise cases.CaseConflict("lesson_research_source_unavailable")
            lesson_pin = _lesson_pin(case.pk, version.pk)
            # Explicit lesson SEARCH is independent of READ_LESSON and canonical
            # case SEARCH. Unknown action adapters must fail closed; no grants.
            guard.permit(case, case, "SEARCH_LESSON", "LESSON", version.pk, version.sha256)
            dto = services._lesson(version, locked, guard)
            if not dto["source_available"] or not dto["can_read_media"]:
                raise cases.CaseConflict("lesson_research_source_unavailable")
            services._privacy(guard, "ANSWER_PART", version.source_part_id)
            part_digest = version.source_snapshot["sha256"]
            latest = (
                RecordingTranscript.objects.filter(case=case, part_id=version.source_part_id)
                .order_by("-number")
                .first()
            )
            if latest is None:
                raise cases.CaseConflict("lesson_research_source_unavailable")
            latest_pin = (latest.pk, latest.digest)
            _verify(latest)
            if not 1 <= len(latest.segments) <= MAX_SEGMENTS:
                raise cases.CaseConflict("lesson_research_source_unavailable")

            with policy.boundary(**common, action="OPEN", scope="CASE") as context:
                context.require(case, "SEARCH")
                generation, usable, status = search._case_data(context, case)
                if status["state"] != "CURRENT":
                    raise cases.CaseConflict("lesson_research_source_unavailable")
                rows = []
                for identifier, source in usable.items():
                    pin = source.pin
                    if (
                        source.kind != "RECORDING_TRANSCRIPT"
                        or pin["part_id"] != str(version.source_part_id)
                        or pin["part_sha256"] != part_digest
                        or pin["transcript_id"] != str(latest.pk)
                        or pin["transcript_digest"] != latest.digest
                    ):
                        continue
                    context.require_search_source(case, pin)
                    index = pin["segment_index"]
                    segment = latest.segments[index]
                    start, end = segment["char_start"], segment["char_end"]
                    if (
                        sha256(latest.text.encode()).hexdigest() != latest.text_sha256
                        or source.text != latest.text[start:end]
                        or sha256(source.text.encode()).hexdigest() != segment["sha256"]
                        or segment["sha256"] != pin["segment_sha256"]
                        or not 0 <= start < end <= len(latest.text)
                        or end - start > 2000
                    ):
                        raise cases.CaseConflict("lesson_research_source_changed")
                    rows.append(
                        dict(
                            text=source.text,
                            segment_url=source.segment_url,
                            pin=pin,
                            start=start,
                            end=end,
                            generation_id=str(generation.pk),
                            document_id=identifier,
                        )
                    )
                if len(rows) != len(latest.segments) or {
                    r["pin"]["segment_index"] for r in rows
                } != set(range(len(rows))):
                    raise cases.CaseConflict("lesson_research_source_unavailable")
                rows.sort(key=lambda row: row["pin"]["segment_index"])
                yield dict(
                    title=version.title,
                    lesson_version_id=str(version.pk),
                    lesson_sha256=version.sha256,
                    lesson_number=version.number,
                    transcript_number=latest.number,
                    rows=rows,
                )
                _enabled(provider)

        # The outer scholarly guard performs its final callbacks after the
        # canonical guard. Recheck both pure pins after all such callbacks,
        # including the native staff-session authority at response completion.
        def final():
            _enabled(provider)
            context.final_pins()
            if (
                identity_snapshot(provider) != identity
                or getattr(settings, "FATWA_SCHOLARLY_LINKS_AUTHORITY", None) is not guard.policy
                or guard.policy.projection_epoch() != guard.epoch
                or timezone.now() >= guard.actor.valid_until
                or _lesson_pin(case.pk, version.pk) != lesson_pin
                or RecordingTranscript.objects.filter(case=case, part_id=version.source_part_id)
                .order_by("-number")
                .values_list("pk", "digest")
                .first()
                != latest_pin
            ):
                raise cases.CaseConflict("lesson_research_source_changed")
            privacy_guard.final_pins()
            _enabled(provider)

        # Last scholarly callbacks may include original-storage reads. Finish all
        # canonical recording byte rechecks before retaining pure final pins.
        context.verify_bytes()
        final()
        from apps.staff_sessions.integration import retain_final_guard

        retain_final_guard(
            final, failure=cases.CaseConflict, code="lesson_research_response_unavailable"
        )
