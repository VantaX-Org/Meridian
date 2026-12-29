from api.services.log_safe import key_ref, mask_email


def test_key_ref_is_a_short_stable_hash():
    assert key_ref("0000100231") == key_ref("0000100231") and len(key_ref("x")) == 12 and "0000100231" not in key_ref("0000100231")


def test_mask_email_keeps_first_char_and_domain():
    assert mask_email("alex@example.com") == "a***@example.com"
    assert mask_email("nonsense") == "***" and mask_email(None) == "***"
