import hashlib


def credential_name(provider: str, user_id: str) -> str:
    # Length-prefix each field so ("a-b", "c") and ("a", "b-c") cannot hash to the same input.
    payload = f"{len(provider)}:{provider}|{len(user_id)}:{user_id}".encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    return f"cred-{digest}"
