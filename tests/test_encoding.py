from cognee_watcher.encoding import decode, encode, relpath_to_name


def test_round_trip_simple():
    assert encode("notes/projects/foo.md") == "notes__projects__foo.md"
    assert decode("notes__projects__foo.md") == "notes/projects/foo.md"


def test_round_trip_with_underscores():
    src = "notes/foo_bar/baz.md"
    assert decode(encode(src)) == src


def test_round_trip_with_double_underscores():
    src = "foo__bar"
    encoded = encode(src)
    assert decode(encoded) == src


def test_round_trip_with_underscore_and_slash():
    src = "_/_"
    encoded = encode(src)
    assert decode(encoded) == src


def test_round_trip_capital_u():
    # An uppercase U in a source name must not be misread as part of `_U`.
    src = "foo_Uxyz"
    encoded = encode(src)
    assert decode(encoded) == src


def test_relpath_to_name():
    assert (
        relpath_to_name("/var/lib/knowledge/notes/foo.md", "/var/lib/knowledge")
        == "notes__foo.md"
    )


def test_relpath_outside_root_raises():
    import pytest

    with pytest.raises(ValueError):
        relpath_to_name("/etc/passwd", "/var/lib/knowledge")


def test_empty_raises():
    import pytest

    with pytest.raises(ValueError):
        encode("")
    with pytest.raises(ValueError):
        decode("")


def test_leading_slash_is_stripped():
    assert encode("/notes/foo.md") == "notes__foo.md"
