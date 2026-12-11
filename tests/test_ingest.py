from pypdf import PdfWriter
from dragdata.ingest import classify_document, inspect_pdf


def test_classifies_common_source_forms():
    assert classify_document("Wage and Tax Statement Form W-2") == "W-2"
    assert classify_document("Proceeds From Broker and Barter Exchange Transactions") == "1099-B"
    assert classify_document("Partner's Share of Income Schedule K-1 Form 1065") == "Schedule K-1 (1065)"


def test_classifies_common_output_forms():
    assert classify_document("Form 1040 U.S. Individual Income Tax Return") == "1040"
    assert classify_document("Schedule D Capital Gains and Losses") == "Schedule D"
    assert classify_document("Form 8889 Health Savings Accounts") == "8889"


def test_unknown_text_is_not_guessed():
    assert classify_document("Some unrelated scanned receipt") == "unclassified"


def test_pdf_inventory_reports_structure_without_values(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    path = tmp_path / "synthetic.pdf"
    with path.open("wb") as stream:
        writer.write(stream)
    result = inspect_pdf(path, "from_account")
    assert result["page_count"] == 1
    assert result["acroform_field_count"] == 0
    assert result["populated_acroform_field_count"] == 0
    assert "filename" not in result
    assert "text" not in result


def test_classifier_uses_form_title_not_cross_references():
    from dragdata.ingest import classify_document

    assert classify_document("SCHEDULE A Itemized Deductions ... see Form W-2 box 1") == "Schedule A"
    assert classify_document("Form 1040 U.S. Individual Income Tax Return attach Schedule B") == "1040"
    assert classify_document("Property tax statement for parcel") == "Property tax statement"
