"""Read-only init check executed inside the API image being restored."""

import os

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError


# Only these additive migrations were verified against earlier API schemas.
# Each pair is (API image head, database head). Revision ordering is insufficient.
_V31 = "0031_operational_evaluation_runs"
_V32 = "0032_curriculum_import_review_hardening"
_V33 = "0033_question_test_inputs"
_COMPATIBLE = {(_V31, _V32), (_V31, _V33), (_V32, _V33)}


def require_compatible_schema(
    image_head: str | None, db_heads: tuple[str, ...]
) -> None:
    if not image_head or len(db_heads) != 1:
        raise SystemExit("Rollback requires a single API and database revision.")
    (db_head,) = db_heads
    if image_head != db_head and (image_head, db_head) not in _COMPATIBLE:
        raise SystemExit(
            "Rollback database revision is incompatible with this API image."
        )


def main() -> None:
    image_head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    try:
        with create_engine(os.environ["DATABASE_URL"]).begin() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            db_heads = MigrationContext.configure(connection).get_current_heads()
    except SQLAlchemyError:
        raise SystemExit("Rollback could not read the database revision.") from None
    require_compatible_schema(image_head, db_heads)
    print(f"Rollback check passed for API {image_head} and database {db_heads[0]}.")


if __name__ == "__main__":
    main()
