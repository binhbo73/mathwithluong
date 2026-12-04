import sqlalchemy as sa

from .catalog_schema import metadata
from .submission_schema import submissions


deletions = sa.Table(
    "submission_deletions", metadata,
    sa.Column("submission_id", sa.Uuid, sa.ForeignKey(submissions.c.id), primary_key=True),
    sa.Column("purge_after", sa.DateTime(timezone=True), nullable=False, index=True),
)
