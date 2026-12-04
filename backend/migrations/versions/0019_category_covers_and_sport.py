"""Replace category covers and add sport without rewriting existing plans."""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    for code in ("art", "food", "walks", "experiences"):
        op.execute(
            sa.text("UPDATE categories SET cover_asset_key=:cover WHERE code=:code").bindparams(
                code=code, cover=f"/images/categories/{code}.webp"
            )
        )
    op.execute(
        sa.text(
            "INSERT INTO categories(code,title,cover_asset_key,enabled) "
            "VALUES ('sport',:title,'/images/categories/sport.webp',true) "
            "ON CONFLICT (code) DO NOTHING"
        ).bindparams(title="Спорт")
    )


def downgrade():
    raise RuntimeError(
        "Категория может использоваться опубликованными планами; "
        "для отката требуется отдельный совместимый план без удаления данных"
    )
