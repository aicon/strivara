"""The application database is created once, when the cluster does not have it."""

from unittest.mock import MagicMock

import pytest

from core.database import application_database_name, ensure_application_database


def test_the_default_database_name_is_strivara(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("DB_DATABASE", raising=False)
    assert application_database_name() == "strivara"


def test_a_database_name_with_a_quote_is_rejected(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DB_DATABASE", 'strivara"')
    with pytest.raises(RuntimeError):
        application_database_name()


def test_an_existing_database_is_left_alone(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DB_DATABASE", "strivara")
    connection = MagicMock()
    connection.execute.return_value.scalar.return_value = 1
    admin = MagicMock()
    admin.connect.return_value.__enter__.return_value = connection
    monkeypatch.setattr("core.database.create_engine", MagicMock(return_value=admin))

    ensure_application_database()

    assert connection.execute.call_count == 1
    admin.dispose.assert_called_once_with()


def test_a_missing_database_is_created(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DB_DATABASE", "strivara")
    connection = MagicMock()
    connection.execute.return_value.scalar.return_value = None
    admin = MagicMock()
    admin.connect.return_value.__enter__.return_value = connection
    monkeypatch.setattr("core.database.create_engine", MagicMock(return_value=admin))

    ensure_application_database()

    statement = connection.execute.call_args_list[1].args[0]
    assert statement.text == 'CREATE DATABASE "strivara"'
