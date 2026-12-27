from app.naming import credential_name


def test_credential_name_is_deterministic() -> None:
    assert credential_name("github", "alice") == credential_name("github", "alice")


def test_credential_name_avoids_delimiter_collisions() -> None:
    assert credential_name("a-b", "c") != credential_name("a", "b-c")
    assert credential_name("a:b", "c") != credential_name("a", "b:c")
    assert credential_name("ab", "c") != credential_name("a", "bc")


def test_credential_name_is_path_safe() -> None:
    name = credential_name("my-provider", "alice/bob?x=1")
    assert name.startswith("cred-")
    digest = name[len("cred-") :]
    assert len(digest) == 64
    assert all(ch in "0123456789abcdef" for ch in digest)
