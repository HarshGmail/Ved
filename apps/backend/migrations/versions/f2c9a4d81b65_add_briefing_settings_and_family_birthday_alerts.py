from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op


revision: str = "f2c9a4d81b65"
down_revision: str | Sequence[str] | None = "e5b8c2a97d41"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "briefing_settings",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("send_at", sa.Time(), server_default=sa.text("'07:30:00'"), nullable=False),
        sa.Column("birthday_alerts", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_briefing_on", sa.Date(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_briefing_settings_user_id_users", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "family_birthday_alerts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("family_person_id", sa.String(length=100), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_family_birthday_alerts_user_id_users", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "family_person_id", "year", name="uq_family_birthday_alerts_user_person_year"),
    )
    op.create_index(op.f("ix_family_birthday_alerts_user_id"), "family_birthday_alerts", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_family_birthday_alerts_user_id"), table_name="family_birthday_alerts")
    op.drop_table("family_birthday_alerts")
    op.drop_table("briefing_settings")
