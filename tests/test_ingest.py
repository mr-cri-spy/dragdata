from dragdata.ingest import classify_document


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
