"""Associate new calculations with users while preserving older unowned rows."""

from alembic import op
import sqlalchemy as sa


revision = "0003_calculation_ownership"
down_revision = "0002_create_calculations"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "calculations", sa.Column("user_id", sa.Integer(), nullable=True),
        schema="calculator",
    )
    op.create_foreign_key(
        "fk_calculations_user_id_users", "calculations", "users",
        ["user_id"], ["id"], source_schema="calculator",
        referent_schema="calculator", ondelete="CASCADE",
    )
    op.create_index(
        "ix_calculations_user_id_id", "calculations", ["user_id", "id"],
        schema="calculator",
    )


def downgrade():
    op.drop_index("ix_calculations_user_id_id", table_name="calculations", schema="calculator")
    op.drop_constraint(
        "fk_calculations_user_id_users", "calculations", type_="foreignkey",
        schema="calculator",
    )
    op.drop_column("calculations", "user_id", schema="calculator")
