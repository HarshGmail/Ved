from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op


revision: str = "b7c3e19a5d24"
down_revision: str | Sequence[str] | None = "a4d9e6c13b58"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "custom_voices",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("gender", sa.String(length=6), nullable=False),
        sa.Column("duration_seconds", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("consented_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 40", name="ck_custom_voices_name_length"),
        sa.CheckConstraint("gender IN ('male', 'female')", name="ck_custom_voices_gender"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_custom_voices_user_id_users", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "name", name="uq_custom_voices_user_id_name"),
    )
    op.create_index(op.f("ix_custom_voices_user_id"), "custom_voices", ["user_id"], unique=False)
    op.create_index(op.f("ix_custom_voices_created_at"), "custom_voices", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_custom_voices_created_at"), table_name="custom_voices")
    op.drop_index(op.f("ix_custom_voices_user_id"), table_name="custom_voices")
    op.drop_table("custom_voices")
