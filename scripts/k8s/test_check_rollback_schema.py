import pytest

from check_rollback_schema import require_compatible_schema


V31 = "0031_operational_evaluation_runs"
V32 = "0032_curriculum_import_review_hardening"
V33 = "0033_question_test_inputs"


@pytest.mark.parametrize(
    ("image", "database"), [(V31, V31), (V31, V32), (V31, V33), (V32, V33), (V33, V33)]
)
def test_rollback_allows_verified_schema_pairs(image, database):
    require_compatible_schema(image, (database,))


@pytest.mark.parametrize(
    ("image", "database_heads"),
    [
        (V33, (V32,)),
        (V31, ("0034_unknown",)),
        ("0030_unknown", (V33,)),
        (V31, (V31, V32)),
        (V31, ()),
        (None, (V33,)),
    ],
)
def test_rollback_rejects_unverified_or_ambiguous_schemas(image, database_heads):
    with pytest.raises(SystemExit):
        require_compatible_schema(image, database_heads)
