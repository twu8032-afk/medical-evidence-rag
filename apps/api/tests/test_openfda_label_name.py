from app.ingestion.openfda_label_name import DEFAULT_LABEL_NAME, extract_label_name
from app.ingestion.openfda import parse_cleaned_openfda_record


def test_brand_name_has_highest_priority_and_normalizes_html_and_whitespace():
    record = {
        "openfda": {
            "brand_name": ["  <b>Arthro&nbsp;Tec</b>\n  "],
            "generic_name": ["Should not win"],
        }
    }

    assert extract_label_name(record) == {
        "label_name": "Arthro Tec",
        "label_name_source": "openfda.brand_name",
    }


def test_cleaned_record_reads_brand_name_from_metadata_openfda():
    record = {
        "retrieval_fields": {"description": ["Label text"]},
        "metadata": {"openfda": {"brand_name": ["ExampleBrand"]}},
    }

    assert extract_label_name(record) == {
        "label_name": "ExampleBrand",
        "label_name_source": "openfda.brand_name",
    }


def test_generic_name_is_used_when_brand_name_is_empty():
    record = {"openfda": {"brand_name": ["", "   "], "generic_name": ["diclofenac sodium"]}}

    assert extract_label_name(record) == {
        "label_name": "diclofenac sodium",
        "label_name_source": "openfda.generic_name",
    }


def test_fallback_fields_use_first_non_empty_displayable_value():
    record = {
        "metadata": {"openfda": {"brand_name": [None, 42], "generic_name": []}},
        "retrieval_fields": {"product_ndc": [None, "", "  "], "package_ndc": ["  12345-678-90  ", "later value"]},
    }

    assert extract_label_name(record) == {
        "label_name": "12345-678-90",
        "label_name_source": "retrieval_fields.package_ndc",
    }


def test_metadata_spl_product_data_elements_is_a_later_fallback():
    record = {
        "metadata": {"spl_product_data_elements": ["Product elements"]},
        "retrieval_fields": {},
    }

    assert extract_label_name(record) == {
        "label_name": "Product elements",
        "label_name_source": "spl_product_data_elements",
    }


def test_spl_and_principal_panel_are_later_fallbacks():
    assert extract_label_name({"spl_product_data_elements": ["Product elements"]})["label_name_source"] == (
        "spl_product_data_elements"
    )
    assert extract_label_name({"package_label_principal_display_panel": ["<p>Panel title</p>"]}) == {
        "label_name": "Panel title",
        "label_name_source": "package_label_principal_display_panel",
    }


def test_missing_or_unusable_fields_use_default_fallback():
    assert extract_label_name({"openfda": "invalid", "product_ndc": {}, "package_ndc": [None, 3]}) == {
        "label_name": DEFAULT_LABEL_NAME,
        "label_name_source": "fallback",
    }


def test_canonicalizer_uses_the_shared_label_name_extractor():
    payload = {
        "source_record_number": 4,
        "retrieval_fields": {
            "description": ["Label description"],
            "product_ndc": ["12345-678-90"],
        },
        "metadata": {
            "id": "label-id-123",
            "set_id": "set-id-456",
            "version": "7",
            "effective_time": "20260920",
        },
        "html_source_fields": {},
    }

    assert parse_cleaned_openfda_record(payload).title == "12345-678-90"


def test_target_record_105_uses_first_spl_product_name_without_changing_payload():
    payload = {
        "source_record_number": 105,
        "retrieval_fields": {"description": ["Label description"]},
        "metadata": {
            "id": "2dc8f0b8-3224-49cd-a707-b6d59de8cc73",
            "set_id": "51e8e913-2557-48db-a99c-95054d21dda7",
            "version": "4",
            "effective_time": "20220113",
            "spl_product_data_elements": [
                "bupropion bupropion hydrochloride BUPROPION HYDROCHLORIDE"
            ],
            "package_label_principal_display_panel": ["image description"],
        },
        "html_source_fields": {},
    }

    assert extract_label_name(payload) == {
        "label_name": "bupropion",
        "label_name_source": "spl_product_data_elements",
    }
    assert parse_cleaned_openfda_record(payload).title == "bupropion"


def test_target_record_16_uses_first_repeated_spl_product_name():
    payload = {
        "source_record_number": 16,
        "retrieval_fields": {"description": ["Label description"]},
        "metadata": {
            "id": "16d75c7a-791a-4a2f-8ae7-384528e31f60",
            "set_id": "a47f8cf6-dbdc-46f7-b0a0-e56adcb8b087",
            "version": "4",
            "effective_time": "20180129",
            "spl_product_data_elements": [
                "Amikacin Sulfate Amikacin Sulfate AMIKACIN SULFATE"
            ],
            "package_label_principal_display_panel": [
                "Package/Label Display Panel, Part 1 of 2 Amikacin Sulfate Injection USP"
            ],
        },
        "html_source_fields": {},
    }

    assert extract_label_name(payload) == {
        "label_name": "Amikacin Sulfate",
        "label_name_source": "spl_product_data_elements",
    }
    assert parse_cleaned_openfda_record(payload).title == "Amikacin Sulfate"
