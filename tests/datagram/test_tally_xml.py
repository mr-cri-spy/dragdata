from __future__ import annotations

import pytest

from dragdata.datagram.tally_xml import TallyXmlError, preview_tally_xml


TALLY_EXPORT = b"""<?xml version="1.0" encoding="UTF-8"?>
<ENVELOPE>
  <HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER>
  <BODY><DATA>
    <TALLYMESSAGE>
      <VOUCHER REMOTEID="invoice-guid-001" VCHTYPE="Sales">
        <DATE>20261201</DATE>
        <VOUCHERTYPENAME>Sales</VOUCHERTYPENAME>
        <VOUCHERNUMBER>SI-001</VOUCHERNUMBER>
        <PARTYLEDGERNAME>Acme Components</PARTYLEDGERNAME>
        <ALLLEDGERENTRIES.LIST>
          <LEDGERNAME>Acme Components</LEDGERNAME><ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>-50000</AMOUNT>
        </ALLLEDGERENTRIES.LIST>
        <ALLLEDGERENTRIES.LIST>
          <LEDGERNAME>Sales</LEDGERNAME><ISPARTYLEDGER>No</ISPARTYLEDGER><AMOUNT>50000</AMOUNT>
        </ALLLEDGERENTRIES.LIST>
      </VOUCHER>
    </TALLYMESSAGE>
    <TALLYMESSAGE>
      <VOUCHER REMOTEID="order-guid-001" VCHTYPE="Sales Order">
        <DATE>20261125</DATE>
        <VOUCHERTYPENAME>Sales Order</VOUCHERTYPENAME>
        <VOUCHERNUMBER>SO-001</VOUCHERNUMBER>
        <PARTYLEDGERNAME>Acme Components</PARTYLEDGERNAME>
        <BUYERORDERNO>PO-9001</BUYERORDERNO>
        <ALLLEDGERENTRIES.LIST>
          <LEDGERNAME>Acme Components</LEDGERNAME><ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>-75000</AMOUNT>
        </ALLLEDGERENTRIES.LIST>
      </VOUCHER>
    </TALLYMESSAGE>
    <TALLYMESSAGE>
      <VOUCHER REMOTEID="receipt-guid-001" VCHTYPE="Receipt">
        <DATE>20261212</DATE>
        <VOUCHERTYPENAME>Receipt</VOUCHERTYPENAME>
        <VOUCHERNUMBER>RC-001</VOUCHERNUMBER>
        <PARTYLEDGERNAME>Acme Components</PARTYLEDGERNAME>
        <UTRNUMBER>UTR-9988</UTRNUMBER>
        <ALLLEDGERENTRIES.LIST>
          <LEDGERNAME>Acme Components</LEDGERNAME><ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>-25000</AMOUNT>
          <BILLALLOCATIONS.LIST><NAME>SI-001</NAME><AMOUNT>-20000</AMOUNT></BILLALLOCATIONS.LIST>
        </ALLLEDGERENTRIES.LIST>
      </VOUCHER>
    </TALLYMESSAGE>
    <TALLYMESSAGE>
      <VOUCHER VCHTYPE="Payment">
        <DATE>20261213</DATE><VOUCHERTYPENAME>Payment</VOUCHERTYPENAME><VOUCHERNUMBER>PM-001</VOUCHERNUMBER>
        <PARTYLEDGERNAME>Acme Components</PARTYLEDGERNAME>
        <ALLLEDGERENTRIES.LIST><LEDGERNAME>Acme Components</LEDGERNAME><ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>1000</AMOUNT></ALLLEDGERENTRIES.LIST>
      </VOUCHER>
    </TALLYMESSAGE>
    <TALLYMESSAGE>
      <VOUCHER VCHTYPE="Sales" ACTION="Cancel">
        <NARRATION>Cancelled by test fixture</NARRATION>
        <VOUCHERTYPENAME>Sales</VOUCHERTYPENAME><VOUCHERNUMBER>SI-CANCEL</VOUCHERNUMBER>
        <PARTYLEDGERNAME>Acme Components</PARTYLEDGERNAME>
        <ALLLEDGERENTRIES.LIST><LEDGERNAME>Acme Components</LEDGERNAME><ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>-1000</AMOUNT></ALLLEDGERENTRIES.LIST>
      </VOUCHER>
    </TALLYMESSAGE>
  </DATA></BODY>
</ENVELOPE>
"""


def test_tally_xml_preview_maps_sales_orders_invoices_and_receipts_read_only():
    result = preview_tally_xml(TALLY_EXPORT, "company-vouchers.xml")

    assert result["format"] == "tally-xml"
    assert {table["record_type_hint"] for table in result["tables"]} == {"order", "invoice", "payment"}

    invoice = next(table for table in result["tables"] if table["record_type_hint"] == "invoice")
    assert invoice["rows"][0]["Invoice Number"] == "SI-001"
    assert invoice["rows"][0]["Tally Voucher ID"] == "invoice-guid-001"
    assert invoice["rows"][0]["Invoice Amount"] == "50000.00"
    assert invoice["rows"][0]["Customer"] == "Acme Components"
    assert invoice["locations"][0] == {"sheet": "Tally Vouchers", "row": 1}

    order = next(table for table in result["tables"] if table["record_type_hint"] == "order")
    assert order["rows"][0]["Order Reference"] == "SO-001"
    assert order["rows"][0]["PO Reference"] == "PO-9001"
    assert order["rows"][0]["PO Amount"] == "75000.00"
    assert order["locations"][0] == {"sheet": "Tally Vouchers", "row": 2}

    receipt = next(table for table in result["tables"] if table["record_type_hint"] == "payment")
    assert receipt["rows"][0]["Invoice Reference"] == "SI-001"
    assert receipt["rows"][0]["Payment Amount"] == "20000.00"
    assert receipt["rows"][0]["Bank Reference"] == "UTR-9988"
    assert receipt["locations"][0] == {"sheet": "Tally Vouchers", "row": 3}
    assert receipt["locations"][1] == {"sheet": "Tally Vouchers", "row": 3}
    assert receipt["rows"][1]["Invoice Reference"] == ""
    assert receipt["rows"][1]["Payment Amount"] == "5000.00"
    assert "not allocated to an invoice" in " ".join(result["warnings"])
    assert "cancelled or deleted" in " ".join(result["warnings"])


def test_tally_xml_preview_rejects_non_tally_and_malicious_xml():
    with pytest.raises(TallyXmlError, match="ENVELOPE"):
        preview_tally_xml(b"<not-tally/>", "wrong.xml")

    malicious = b"""<!DOCTYPE ENVELOPE [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
    <ENVELOPE><BODY>&xxe;</BODY></ENVELOPE>"""
    with pytest.raises(TallyXmlError, match="safe XML"):
        preview_tally_xml(malicious, "unsafe.xml")


def test_tally_xml_preview_enforces_voucher_row_limit():
    with pytest.raises(TallyXmlError, match="more than 1 vouchers"):
        preview_tally_xml(TALLY_EXPORT, "too-many.xml", max_rows=1)


def test_tally_sales_order_uses_inventory_amount_when_party_total_is_absent():
    xml = b"""<ENVELOPE><HEADER><STATUS>1</STATUS></HEADER><BODY><DATA>
      <TALLYMESSAGE><VOUCHER VCHTYPE="Sales Order">
        <DATE>20261201</DATE><VOUCHERTYPENAME>Sales Order</VOUCHERTYPENAME>
        <VOUCHERNUMBER>SO-INV-1</VOUCHERNUMBER><PARTYLEDGERNAME>Veda Industrial</PARTYLEDGERNAME>
        <ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>Component A</STOCKITEMNAME><AMOUNT>12000</AMOUNT></ALLINVENTORYENTRIES.LIST>
        <ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>Component B</STOCKITEMNAME><AMOUNT>8000</AMOUNT></ALLINVENTORYENTRIES.LIST>
      </VOUCHER></TALLYMESSAGE></DATA></BODY></ENVELOPE>"""
    result = preview_tally_xml(xml, "orders.xml")
    table = result["tables"][0]
    assert table["record_type_hint"] == "order"
    assert table["rows"][0]["PO Amount"] == "20000.00"


def test_duplicate_invoice_numbers_keep_distinct_tally_source_ids():
    xml = b"""<ENVELOPE><HEADER><STATUS>1</STATUS></HEADER><BODY><DATA>
      <TALLYMESSAGE><VOUCHER VCHTYPE="Sales">
        <DATE>20261201</DATE><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME>
        <VOUCHERNUMBER>SI-DUP</VOUCHERNUMBER><PARTYLEDGERNAME>Customer A</PARTYLEDGERNAME>
        <ALLLEDGERENTRIES.LIST><LEDGERNAME>Customer A</LEDGERNAME><ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>-500</AMOUNT></ALLLEDGERENTRIES.LIST>
      </VOUCHER></TALLYMESSAGE>
      <TALLYMESSAGE><VOUCHER VCHTYPE="Sales">
        <DATE>20261201</DATE><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME>
        <VOUCHERNUMBER>SI-DUP</VOUCHERNUMBER><PARTYLEDGERNAME>Customer A</PARTYLEDGERNAME>
        <ALLLEDGERENTRIES.LIST><LEDGERNAME>Customer A</LEDGERNAME><ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>-500</AMOUNT></ALLLEDGERENTRIES.LIST>
      </VOUCHER></TALLYMESSAGE>
    </DATA></BODY></ENVELOPE>"""
    result = preview_tally_xml(xml, "duplicates.xml")
    invoices = result["tables"][0]["rows"]
    assert len(invoices) == 2
    assert {row["Invoice Number"] for row in invoices} == {"SI-DUP"}
    assert len({row["Tally Voucher ID"] for row in invoices}) == 2


def test_tally_standard_ledger_entries_list_shape_maps_sales_invoice():
    xml = b"""<ENVELOPE>
      <HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER>
      <BODY><DATA><TALLYMESSAGE><VOUCHER>
        <DATE>20261201</DATE>
        <VOUCHERTYPENAME>Sales</VOUCHERTYPENAME>
        <VOUCHERNUMBER>SI-STANDARD-1</VOUCHERNUMBER>
        <PERSISTEDVIEW>Accounting Voucher View</PERSISTEDVIEW>
        <LEDGERENTRIES.LIST>
          <LEDGERNAME>Acme Components</LEDGERNAME>
          <ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE>
          <ISPARTYLEDGER>Yes</ISPARTYLEDGER>
          <AMOUNT>-21546.00</AMOUNT>
          <BILLALLOCATIONS.LIST>
            <NAME>SI-STANDARD-1</NAME>
            <BILLTYPE>New Ref</BILLTYPE>
            <AMOUNT>-21546.00</AMOUNT>
          </BILLALLOCATIONS.LIST>
        </LEDGERENTRIES.LIST>
        <LEDGERENTRIES.LIST>
          <LEDGERNAME>Sales</LEDGERNAME>
          <ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>
          <AMOUNT>21546.00</AMOUNT>
        </LEDGERENTRIES.LIST>
      </VOUCHER></TALLYMESSAGE></DATA></BODY>
    </ENVELOPE>"""
    result = preview_tally_xml(xml, "daybook.xml")
    invoice = result["tables"][0]["rows"][0]
    assert invoice["Invoice Number"] == "SI-STANDARD-1"
    assert invoice["Invoice Amount"] == "21546.00"
    assert invoice["Customer"] == "Acme Components"


def test_tally_standard_ledger_entries_receipt_splits_bill_allocation():
    xml = b"""<ENVELOPE>
      <HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER>
      <BODY><DATA><TALLYMESSAGE><VOUCHER>
        <DATE>20261212</DATE>
        <VOUCHERTYPENAME>Receipt</VOUCHERTYPENAME>
        <VOUCHERNUMBER>RC-STANDARD-1</VOUCHERNUMBER>
        <PARTYLEDGERNAME>Acme Components</PARTYLEDGERNAME>
        <LEDGERENTRIES.LIST>
          <LEDGERNAME>Acme Components</LEDGERNAME>
          <ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>
          <ISPARTYLEDGER>Yes</ISPARTYLEDGER>
          <AMOUNT>25000.00</AMOUNT>
          <BILLALLOCATIONS.LIST>
            <NAME>SI-001</NAME><BILLTYPE>Agst Ref</BILLTYPE><AMOUNT>20000.00</AMOUNT>
          </BILLALLOCATIONS.LIST>
        </LEDGERENTRIES.LIST>
        <LEDGERENTRIES.LIST>
          <LEDGERNAME>HDFC Bank</LEDGERNAME>
          <ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE>
          <AMOUNT>-25000.00</AMOUNT>
        </LEDGERENTRIES.LIST>
      </VOUCHER></TALLYMESSAGE></DATA></BODY>
    </ENVELOPE>"""
    result = preview_tally_xml(xml, "receipts.xml")
    receipts = result["tables"][0]
    assert receipts["record_type_hint"] == "payment"
    assert receipts["rows"][0]["Invoice Reference"] == "SI-001"
    assert receipts["rows"][0]["Payment Amount"] == "20000.00"
    assert receipts["rows"][1]["Invoice Reference"] == ""
    assert receipts["rows"][1]["Payment Amount"] == "5000.00"
    assert receipts["locations"][0] == receipts["locations"][1]
