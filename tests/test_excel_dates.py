from datetime import datetime

import pytest
from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, to_excel
from rdflib import Literal, URIRef
from rdflib.namespace import DCTERMS, XSD

from vocexcel.convert_040 import extract_concept_scheme as extract_040
from vocexcel.convert_043 import extract_concept_scheme as extract_043


@pytest.mark.parametrize("epoch", [CALENDAR_WINDOWS_1900, CALENDAR_MAC_1904])
@pytest.mark.parametrize("date_format", ["serial", "datetime", "iso"])
@pytest.mark.parametrize("version", ["040", "043"])
def test_concept_scheme_dates(epoch, date_format, version):
    workbook = Workbook()
    workbook.epoch = epoch
    sheet = workbook.active
    created = datetime(2009, 7, 14)
    modified = datetime(2020, 6, 23)
    sheet["B2"] = "https://example.com/vocabulary"
    sheet["B3"] = "Example vocabulary"
    sheet["B4"] = "Example definition"
    for address, value in [("B5", created), ("B6", modified)]:
        if date_format == "serial":
            value = to_excel(value, epoch=epoch)
        elif date_format == "iso":
            value = value.date().isoformat()
        sheet[address] = value
    sheet["B7"] = "CGI"
    sheet["B8"] = "CGI"
    sheet["B10"] = "Created for testing"

    scheme = extract_040(sheet) if version == "040" else extract_043(sheet, {})
    assert scheme.created == created.date()
    assert scheme.modified == modified.date()
    graph = scheme.to_graph()
    subject = URIRef(sheet["B2"].value)
    assert (
        subject,
        DCTERMS.created,
        Literal(created.date(), datatype=XSD.date),
    ) in graph
    assert (
        subject,
        DCTERMS.modified,
        Literal(modified.date(), datatype=XSD.date),
    ) in graph
