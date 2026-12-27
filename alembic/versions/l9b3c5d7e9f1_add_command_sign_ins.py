"""Add commands.sign_ins (the account providers a package uses).

Revision ID: l9b3c5d7e9f1
Revises: k8a2b4c6d8e0
Create Date: 2026-12-27
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "l9b3c5d7e9f1"
down_revision: Union[str, None] = "k8a2b4c6d8e0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("commands", sa.Column("sign_ins", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("commands", "sign_ins")
