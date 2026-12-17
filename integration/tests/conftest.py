"""Disposable owner migrations; no production URL or monorepo checkout."""
import docker
import pytest
from controlplane_db import migrations
from testcontainers.postgres import PostgresContainer


@pytest.fixture(scope='session')
def require_docker():
    docker.from_env().ping()


@pytest.fixture(scope='session')
def migrated_postgres(require_docker):
    with PostgresContainer(
        'postgres:17.12-alpine@sha256:af0fdbc877fc571fd90e131fc083cd84b6ab35e2123a34192592c016cffb8428',
        driver='psycopg',
    ) as pg:
        url = pg.get_connection_url()
        migrations.upgrade(url, chains=['events'])
        yield url


@pytest.fixture(scope='session')
def db_async_url(migrated_postgres):
    return migrated_postgres.replace('+psycopg', '+asyncpg')
