from schema import OutputValidator


def test_accepts_published_worked_output(dataset, sample_requests):
    payload = (dataset / "sample_output.csv").read_bytes()
    result = OutputValidator().validate_csv(payload, expected_case_ids=set(sample_requests))
    assert result.valid, result.issues
    assert result.row_count == 37


def test_rejects_invalid_serializations_and_schema_mutations(dataset, sample_requests):
    payload = (dataset / "sample_output.csv").read_bytes()
    header, _, rows = payload.partition(b"\n")
    validator = OutputValidator()
    ids = set(sample_requests)
    examples = (
        (b"\xff" + payload, "encoding"),
        (payload.replace(b"\n", b"\r\n"), "line_endings"),
        (header.replace(b"case_id", b"case") + b"\n" + rows, "header"),
        (payload.replace(b'""allocation_usd"":55', b'""ignored"":55', 1),
         "allocations_json[0].allocation_usd"),
        (payload.replace(b'""allocation_usd"":55', b'""allocation_usd"":55,""allocation_usd"":55', 1),
         "allocations_json"),
        (payload.replace(b'""allocation_usd"":55', b'""allocation_usd"":\n55', 1),
         "allocations_json"),
        (payload.replace(b"case_02,", b"case_01,", 1), "case_id"),
    )
    for invalid, field in examples:
        assert invalid != payload
        result = validator.validate_csv(invalid, expected_case_ids=ids)
        assert not result.valid, field
        assert field in {issue.field for issue in result.issues}
