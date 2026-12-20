from __future__ import annotations

from dragdata.datagram.tally_xml import preview_tally_xml


H = {"x-datagram-client": "web"}


def test_tally_xml_preview_endpoint_is_workspace_scoped_and_read_only(dg):
    ws = dg.workspace("Tally import preview")
    xml = b"""<ENVELOPE>
      <HEADER><STATUS>1</STATUS></HEADER>
      <BODY><DATA><TALLYMESSAGE><VOUCHER VCHTYPE="Sales">
        <DATE>20261201</DATE><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME>
        <VOUCHERNUMBER>SI-API-1</VOUCHERNUMBER><PARTYLEDGERNAME>Veda Industrial</PARTYLEDGERNAME>
        <ALLLEDGERENTRIES.LIST><LEDGERNAME>Veda Industrial</LEDGERNAME>
          <ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>-25000</AMOUNT></ALLLEDGERENTRIES.LIST>
      </VOUCHER></TALLYMESSAGE></DATA></BODY>
    </ENVELOPE>"""
    response = dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/tally/preview?filename=daybook.xml",
        content=xml,
        headers=H,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["format"] == "tally-xml"
    assert body["tables"][0]["record_type_hint"] == "invoice"
    assert body["tables"][0]["rows"][0]["Invoice Number"] == "SI-API-1"
    assert dg.client.get(f"/api/dg/workspaces/{ws}/cashflow/summary", headers=H).json()["records"] == 0


def test_tally_xml_preview_rejects_wrong_extension_and_non_members(dg):
    ws = dg.workspace("Tally access guard")
    wrong_type = dg.client.post(
        f"/api/dg/workspaces/{ws}/cashflow/tally/preview?filename=daybook.csv",
        content=b"<ENVELOPE/>",
        headers=H,
    )
    assert wrong_type.status_code == 415

    stranger = dg.new_user("tally-stranger@example.com")
    denied = stranger.post(
        f"/api/dg/workspaces/{ws}/cashflow/tally/preview?filename=daybook.xml",
        content=b"<ENVELOPE/>",
        headers=H,
    )
    assert denied.status_code == 404
