from decimal import Decimal
import pytest
from dragdata.reconcile_wages import unique_amount_from_fields


def test_repeated_w2_copies_must_resolve_to_one_unique_value():
    fields = {
        "Copy1.f2_09[0]": {"/V": "125000"},
        "CopyB.f2_09[0]": {"/V": "125000"},
        "CopyC.f2_09[0]": {"/V": ""},
    }
    assert unique_amount_from_fields(fields, {"field_name_suffix": "f2_09[0]"}) == Decimal("125000")


def test_conflicting_w2_copy_values_are_not_silently_chosen():
    fields = {
        "Copy1.f2_09[0]": {"/V": "125000"},
        "CopyB.f2_09[0]": {"/V": "124000"},
    }
    with pytest.raises(ValueError):
        unique_amount_from_fields(fields, {"field_name_suffix": "f2_09[0]"})


def test_form1040_mapping_uses_exact_template_field_name():
    fields = {
        "topmostSubform[0].Page1[0].f1_47[0]": {"/V": "220000"}
    }
    assert unique_amount_from_fields(
        fields,
        {"field_name": "topmostSubform[0].Page1[0].f1_47[0]"}
    ) == Decimal("220000")
