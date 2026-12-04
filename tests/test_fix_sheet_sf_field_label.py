"""SF fields in the fix sheet carry the profile field's name, not TABLE.FIELD (mmbatho 2026-12-03, phone extension)."""
from api.services.fix_sheet import field_label, sf_location


def test_sf_field_gets_canonical_label_and_location_names_it():
    assert field_label("PERPHONE.EXTENSION") == "Extension"
    loc = sf_location("PERPHONE.EXTENSION")
    assert "Contact Information (phone)" in loc and '"Extension"' in loc


def test_unknown_field_keeps_sap_name_and_plain_location():
    assert field_label("PERPHONE.NOT_A_FIELD") == "PERPHONE.NOT_A_FIELD"
    assert sf_location("PERPHONE.NOT_A_FIELD").endswith("Contact Information (phone)")
    assert sf_location("MARA.MEINS") is None
