"""Bind a question test run to the exact draft and cases it exercised."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0033_question_test_inputs"
down_revision: str | Sequence[str] | None = "0032_curriculum_import_review_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The original draft inputs cannot be reconstructed from historical case results.
    op.add_column("question_test_runs", sa.Column("input_digest", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("question_test_runs", "input_digest")
