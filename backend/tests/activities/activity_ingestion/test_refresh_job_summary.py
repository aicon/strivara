"""Tests for detailed refresh job summary (created vs skipped duplicates)."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import modules.activities.activity_ingestion.contracts as ingestion_contracts
import modules.activities.activity_ingestion.provider_registry as provider_registry
import modules.activities.activity_ingestion.refresh_entry_service as refresh_entry_service
import modules.activities.activity_ingestion.service as ingestion_service


def test_sync_linked_providers_summary_separates_created_and_skipped():
    created_item = SimpleNamespace(id=101, name="New Run", start_time=datetime(2026, 12, 26, 7, 0, tzinfo=UTC))
    skipped_item = SimpleNamespace(id=102, name="Dup Run", start_time=datetime(2026, 12, 25, 7, 0, tzinfo=UTC))
    provider_registry.clear()
    try:
        provider_registry.register(
            provider_registry.ActivityProvider(
                name="mock_gh",
                fetch_window=lambda _u, _s, _e: ingestion_contracts.ProviderRefreshSummary(
                    created=[created_item],
                    skipped_duplicates=[skipped_item],
                ),
                linked_user_ids=lambda _a, _l: [],
            )
        )
        provider_registry.register(
            provider_registry.ActivityProvider(
                name="mock_legacy",
                fetch_window=lambda _u, _s, _e: [SimpleNamespace(id=103, name="Legacy Run", start_time=None)],
                linked_user_ids=lambda _a, _l: [],
            )
        )
        summary = refresh_entry_service.sync_linked_providers_summary(1)
        assert [a.id for a in summary.created] == [101, 103]
        assert [a.id for a in summary.skipped_duplicates] == [102]
    finally:
        provider_registry.clear()


def test_run_refresh_job_records_skipped_duplicates():
    fake_db = MagicMock()
    fake_db.__enter__.return_value = fake_db
    fake_db.__exit__.return_value = False
    created = SimpleNamespace(id=11, name="Morning Run", start_time=None, timezone=None)
    skipped = SimpleNamespace(
        id=12,
        name="Evening Walk",
        start_time=datetime(2026, 12, 26, 18, 0, tzinfo=UTC),
        timezone="Europe/Budapest",
    )

    with (
        patch.object(ingestion_service.core_database, "SessionLocal", return_value=fake_db),
        patch.object(
            ingestion_service.activity_ingestion_crud,
            "get_refresh_scope",
            return_value=(1, "google_health", None, None),
        ),
        patch.object(ingestion_service.activity_ingestion_crud, "mark_processing", return_value=True),
        patch.object(
            ingestion_service.activity_ingestion_refresh_entry_service,
            "sync_linked_providers_summary",
            return_value=ingestion_contracts.ProviderRefreshSummary(
                created=[created],
                skipped_duplicates=[skipped],
            ),
        ),
        patch.object(ingestion_service.activity_ingestion_crud, "mark_completed") as mock_completed,
    ):
        ingestion_service.run_refresh_job("job-123", MagicMock())

    mock_completed.assert_called_once()
    args, kwargs = mock_completed.call_args
    assert args[0] == "job-123"
    assert args[1] == [11]
    assert kwargs["skipped_duplicates"] == [
        {
            "name": "Evening Walk",
            "start_time": "2026-12-26T18:00:00+00:00",
            "timezone": "Europe/Budapest",
        }
    ]


def test_run_refresh_job_passes_explicit_is_auto_refresh_based_on_scope():
    fake_db = MagicMock()
    fake_db.__enter__.return_value = fake_db
    fake_db.__exit__.return_value = False
    start = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
    end = datetime(2026, 12, 27, 23, 59, 59, tzinfo=UTC)

    with (
        patch.object(ingestion_service.core_database, "SessionLocal", return_value=fake_db),
        patch.object(ingestion_service.activity_ingestion_crud, "mark_processing", return_value=True),
        patch.object(ingestion_service.activity_ingestion_crud, "mark_completed"),
        patch.object(
            ingestion_service.activity_ingestion_refresh_entry_service,
            "sync_linked_providers_summary",
            return_value=ingestion_contracts.ProviderRefreshSummary(created=[], skipped_duplicates=[]),
        ) as mock_sync,
    ):
        with patch.object(
            ingestion_service.activity_ingestion_crud,
            "get_refresh_scope",
            return_value=(1, None, None, None),
        ):
            ingestion_service.run_refresh_job("job-auto", MagicMock())
        assert mock_sync.call_args.kwargs["is_auto_refresh"] is True

        with patch.object(
            ingestion_service.activity_ingestion_crud,
            "get_refresh_scope",
            return_value=(1, "google_health", start, end),
        ):
            ingestion_service.run_refresh_job("job-manual", MagicMock())
        assert mock_sync.call_args.kwargs["is_auto_refresh"] is False
