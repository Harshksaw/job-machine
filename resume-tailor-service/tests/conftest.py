import os

import pytest

# app/main.py calls load_dotenv() on import, which loads the local Postgres URLs
# from .env. Without this, importing the app in a test would point every
# store at the app database. Tests choose a backend explicitly instead.
_DATABASE_VARS = ("DATABASE_URL", "DATABASE_URL_UNPOOLED")



# The same .env carries the Langfuse keys, and telemetry is set up when the app is
# imported. load_dotenv never overrides a variable that is already set, so blanking
# these keeps test spans out of the real Langfuse project.
_EXPORTER_VARS = (
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
)


def pytest_configure(config):
    for name in _DATABASE_VARS:
        os.environ.pop(name, None)
    # A PIPELINE_WORKERS in .env would start the worker pool in any test that enters
    # the app lifespan.
    os.environ.pop("PIPELINE_WORKERS", None)
    for name in _EXPORTER_VARS:
        os.environ[name] = ""


@pytest.fixture(autouse=True)
def no_private_answers(monkeypatch, tmp_path_factory):
    """The standing answer rules read docs/PERSONAL-ANSWERS.md; a test must never read the real one."""
    from app import standing_answers
    monkeypatch.setattr(standing_answers, "ANSWERS_PATH", tmp_path_factory.getbasetemp() / "no-answers.md")


@pytest.fixture(autouse=True)
def no_database_url(monkeypatch):
    for name in _DATABASE_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("PIPELINE_WORKERS", raising=False)


@pytest.fixture(autouse=True)
def pipeline_store_in_tmp(monkeypatch, tmp_path):
    """Runs, attempts, funnel events and the remote_boards harvest default to the real data/ folder. Any route that
    records a funnel event (research promote and dismiss, run cancel) would write there,
    so every test gets a temp folder unless it sets its own."""
    from app.pipeline import store

    from app.pipeline import funnel, quotas, reconciler

    monkeypatch.setattr(store, "DATA_DIR", tmp_path / "pipeline-store")
    monkeypatch.setattr(store, "_JSON_BACKENDS", {})
    # The remote_boards task writes its harvest where the Flow tab reads it.
    monkeypatch.setattr(funnel, "HARVEST_DIR", tmp_path / "harvest-store")
    monkeypatch.setattr(quotas, "DATA_DIR", tmp_path / "quota-store")
    monkeypatch.setattr(reconciler, "DATA_DIR", tmp_path / "reconciler-store")
    monkeypatch.setattr(reconciler, "_LAST_SUMMARY", None)
