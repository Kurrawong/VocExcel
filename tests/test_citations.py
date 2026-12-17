"""Concept citations: one per line, commas kept, typed by content (issue #29)."""

from pathlib import Path

import pytest
from openpyxl import load_workbook as openpyxl_load_workbook
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, SDO, SKOS, XSD

from vocexcel.convert import excel_to_rdf, rdf_to_excel
from vocexcel.utils import (
    citation_literal,
    join_citations,
    load_workbook,
    split_citations,
)

TESTS_DATA_DIR_PATH = Path(__file__).parent.absolute() / "data"

OKRUSCH = "Okrusch, M and Frimmel, HE 2020, Orthomagmatic mineral deposits"
BARNES = (
    "Barnes, SJ and Fiorentini, ML 2012, Komatiite magmas and sulfide nickel "
    "deposits: Economic Geology,\xa0v.\xa0107, p. 755-780."
)


@pytest.mark.parametrize(
    "cell, expected",
    [
        (None, []),
        ("", []),
        ("   \n\n ", []),
        (OKRUSCH, [OKRUSCH]),
        (f'"{OKRUSCH}"', [f'"{OKRUSCH}"']),
        (f"{OKRUSCH}\n\n{BARNES}", [OKRUSCH, BARNES]),
        (f"{OKRUSCH}\r\n\r\n{BARNES}", [OKRUSCH, BARNES]),
        (f"\n{OKRUSCH}\n  \n\n\n{BARNES}\n", [OKRUSCH, BARNES]),
        # a single line break separates citations too
        (f"{OKRUSCH}\n{BARNES}", [OKRUSCH, BARNES]),
        ("https://example.com/paper", ["https://example.com/paper"]),
        # only \r\n, \r and \n separate citations, not other line-like characters
        (f"{OKRUSCH}\r{BARNES}", [OKRUSCH, BARNES]),
        ("a\x0cb\u2028c\x85d", ["a\x0cb\u2028c\x85d"]),
    ],
)
def test_split_citations(cell, expected):
    assert split_citations(cell) == expected


def test_citation_literal():
    assert citation_literal(OKRUSCH) == Literal(OKRUSCH)
    assert citation_literal("https://doi.org/10.1007/978-3-662-57316-7_21") == Literal(
        "https://doi.org/10.1007/978-3-662-57316-7_21", datatype=XSD.anyURI
    )
    # text that mentions a URL is still text
    text_with_url = "Sillitoe, RH 2010, Porphyry copper systems. https://doi.org/x"
    assert citation_literal(text_with_url) == Literal(text_with_url)


def test_join_citations():
    assert join_citations([]) is None
    url = "https://example.com/paper"
    cell = join_citations([Literal(OKRUSCH), Literal(url, datatype=XSD.anyURI)])
    assert cell == f"{OKRUSCH}\n{url}"
    assert split_citations(cell) == [OKRUSCH, url]


@pytest.fixture(scope="module")
def concept_row_4() -> URIRef:
    """The concept in row 4 of tests/data/100.xlsx."""
    wb = openpyxl_load_workbook(TESTS_DATA_DIR_PATH / "100.xlsx")
    return URIRef(wb["Concepts"]["A4"].value)


def _convert_100_with(tmp_path, sheet: str, cell: str, value: str):
    """Converts tests/data/100.xlsx with one cell replaced."""
    wb = openpyxl_load_workbook(TESTS_DATA_DIR_PATH / "100.xlsx")
    wb[sheet][cell] = value
    xl_file = tmp_path / "citations.xlsx"
    wb.save(xl_file)
    return excel_to_rdf(load_workbook(xl_file), output_format="graph")


def _concept_with_citation(tmp_path, concept: URIRef, citation: str):
    """The citations of the concept in row 4 when its Citation cell (G4) is set."""
    g = _convert_100_with(tmp_path, "Concepts", "G4", citation)
    return list(g.objects(concept, SDO.citation))


@pytest.mark.parametrize(
    "value, expected",
    [
        (OKRUSCH, Literal(OKRUSCH)),
        (
            "https://example.com/p",
            Literal("https://example.com/p", datatype=XSD.anyURI),
        ),
        # a URL followed by text is text, as for concept citations
        ("https://example.com/p and more", Literal("https://example.com/p and more")),
    ],
)
def test_concept_scheme_citation_typed_like_concepts(tmp_path, value, expected):
    g = _convert_100_with(tmp_path, "Concept Scheme", "B13", value)
    scheme = next(g.subjects(RDF.type, SKOS.ConceptScheme))
    assert list(g.objects(scheme, SDO.citation)) == [expected]


def test_concept_scheme_citations_one_per_line(tmp_path):
    g = _convert_100_with(tmp_path, "Concept Scheme", "B13", f"{OKRUSCH}\n{BARNES}")
    scheme = next(g.subjects(RDF.type, SKOS.ConceptScheme))
    assert set(g.objects(scheme, SDO.citation)) == {Literal(OKRUSCH), Literal(BARNES)}


def test_excel_to_rdf_keeps_commas(tmp_path, concept_row_4):
    assert _concept_with_citation(tmp_path, concept_row_4, OKRUSCH) == [
        Literal(OKRUSCH)
    ]


def test_excel_to_rdf_multiple_citations(tmp_path, concept_row_4):
    url = "https://doi.org/10.1080/08120099.2017.1297330"
    objects = _concept_with_citation(
        tmp_path, concept_row_4, f"{OKRUSCH}\n{BARNES}\n\n{url}"
    )
    assert sorted(objects) == sorted(
        [Literal(OKRUSCH), Literal(BARNES), Literal(url, datatype=XSD.anyURI)]
    )


def test_rdf_to_excel_round_trips_citations(tmp_path):
    concept = "https://linked.data.gov.au/def/induration-style/duricrust"
    url = "https://example.com/paper"
    rdf_file = tmp_path / "citations.ttl"
    rdf_file.write_text(
        (TESTS_DATA_DIR_PATH / "085_rdf.ttl").read_text()
        + f"""
<{concept}> <https://schema.org/citation> "{OKRUSCH}" ,
        "{url}"^^<http://www.w3.org/2001/XMLSchema#anyURI> .
"""
    )
    xl_file = tmp_path / "citations.xlsx"
    rdf_to_excel(rdf_file, output_file=xl_file)

    ws = openpyxl_load_workbook(xl_file)["Concepts"]
    cells = [ws[f"G{r}"].value for r in range(4, ws.max_row + 1)]
    assert f"{OKRUSCH}\n{url}" in cells  # one citation per line

    g = excel_to_rdf(load_workbook(xl_file), output_format="graph")
    assert set(g.objects(URIRef(concept), SDO.citation)) == {
        Literal(OKRUSCH),
        Literal(url, datatype=XSD.anyURI),
    }


def test_rdf_to_excel_round_trips_concept_scheme_citations(tmp_path):
    url = "https://example.com/paper"
    g = Graph().parse(TESTS_DATA_DIR_PATH / "085_rdf.ttl")
    scheme = next(g.subjects(RDF.type, SKOS.ConceptScheme))
    g.add((scheme, SDO.citation, Literal(OKRUSCH)))
    g.add((scheme, SDO.citation, Literal(url, datatype=XSD.anyURI)))
    rdf_file = tmp_path / "scheme-citations.ttl"
    g.serialize(destination=rdf_file, format="turtle")
    xl_file = tmp_path / "scheme-citations.xlsx"
    rdf_to_excel(rdf_file, output_file=xl_file)

    ws = openpyxl_load_workbook(xl_file)["Concept Scheme"]
    assert ws["B13"].value == f"{OKRUSCH}\n{url}"  # one citation per line

    g2 = excel_to_rdf(load_workbook(xl_file), output_format="graph")
    assert set(g2.objects(scheme, SDO.citation)) == {
        Literal(OKRUSCH),
        Literal(url, datatype=XSD.anyURI),
    }
