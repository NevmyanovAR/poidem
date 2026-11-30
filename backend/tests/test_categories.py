"""Five category identities, protected plan API and additive data migration."""

import importlib.util
import uuid
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select
from test_accounts import clients as clients
from test_plans import body, create, publish
from test_plans import members as members

from poidem.db.models import Category, Plan

pytestmark = pytest.mark.database

EXISTING = {
    "art": "Искусство",
    "food": "Кофе и еда",
    "walks": "Прогулки",
    "experiences": "Впечатления",
}


@pytest.mark.parametrize("code", [*EXISTING, "sport"])
def test_category_create_publish_filter_and_cover(members, migration_engine, code):
    (author, account), (candidate, _) = members
    reference = candidate.get("/api/v1/reference-data").json()["categories"]
    labels = {item["code"]: item["title"] for item in reference}
    assert labels == EXISTING | {"sport": "Спорт"}
    created = create(author, account, body(category_code=code))
    assert created.status_code == 201, created.text
    plan = created.json()["plan"]
    assert plan["category_code"] == code
    assert plan["image"] == f"/images/categories/{code}.webp"
    result = publish(author, account, plan)
    assert result.status_code == 200, result.text
    with migration_engine.connect() as connection:
        assert (
            connection.scalar(select(Plan.category_code).where(Plan.id == uuid.UUID(plan["id"])))
            == code
        )
    assert author.get(f"/api/v1/plans?category={code}").json()["items"] == []
    visible = candidate.get(f"/api/v1/plans?category={code}").json()["items"]
    assert [item["id"] for item in visible] == [plan["id"]]
    assert visible[0]["image"] == f"/images/categories/{code}.webp"
    other = "art" if code != "art" else "sport"
    assert candidate.get(f"/api/v1/plans?category={other}").json()["items"] == []


def test_category_migration_preserves_existing_published_plan_and_titles(members, migration_engine):
    author, account = members[0]
    plan = publish(author, account, create(author, account).json()["plan"]).json()["plan"]
    path = Path(__file__).parents[1] / "migrations/versions/0019_category_covers_and_sport.py"
    spec = importlib.util.spec_from_file_location("category_data_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with migration_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(
                Category.__table__.update().where(Category.code == "food").values(enabled=False)
            )
            original_enabled = dict(
                connection.execute(
                    select(Category.code, Category.enabled).where(Category.code.in_(EXISTING))
                ).all()
            )
            original = dict(
                connection.execute(
                    select(Category.code, Category.title).where(Category.code.in_(EXISTING))
                ).all()
            )
            original_plan = (
                connection.execute(select(Plan.__table__).where(Plan.id == uuid.UUID(plan["id"])))
                .mappings()
                .one()
            )
            connection.execute(Category.__table__.delete().where(Category.code == "sport"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                migration.upgrade()
            assert (
                dict(
                    connection.execute(
                        select(Category.code, Category.title).where(Category.code.in_(EXISTING))
                    ).all()
                )
                == original
                == EXISTING
            )
            assert (
                dict(
                    connection.execute(
                        select(Category.code, Category.enabled).where(Category.code.in_(EXISTING))
                    ).all()
                )
                == original_enabled
            )
            assert (
                connection.execute(select(Plan.__table__).where(Plan.id == uuid.UUID(plan["id"])))
                .mappings()
                .one()
                == original_plan
            )
            assert (
                connection.scalar(select(Category.title).where(Category.code == "sport")) == "Спорт"
            )
        finally:
            transaction.rollback()
