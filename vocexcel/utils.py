import json
import logging
import re
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import Dict, Iterable, Tuple, Union
from typing import Literal as TypeLiteral

import pyshacl
from colorama import Fore, Style
from openpyxl import load_workbook as _load_workbook
from openpyxl.styles import Font
from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet
from pyshacl.pytypes import GraphLike
from rdflib import BNode, Graph, Literal, Namespace, Node, URIRef
from rdflib.namespace import DCTERMS, PROV, RDF, SDO, SH, SKOS, XSD

from vocexcel import profiles

EXCEL_FILE_ENDINGS = ["xlsx"]
RDF_FILE_ENDINGS = {
    ".ttl": "ttl",
    ".rdf": "xml",
    ".xml": "xml",
    ".json-ld": "json-ld",
    ".json": "json-ld",
    ".nt": "nt",
    ".n3": "n3",
}
KNOWN_FILE_ENDINGS = [str(x) for x in RDF_FILE_ENDINGS.keys()] + EXCEL_FILE_ENDINGS
KNOWN_TEMPLATE_VERSIONS = [
    "0.2.1",
    "0.3.0",
    "0.4.0",
    "0.4.1",
    "0.4.2",
    "0.4.3",
    "0.4.4",
    "0.5.0",
    "0.6.0",
    "0.6.2",
    "0.6.3",
    "0.7.0",
    "0.7.1",
    "0.8.5",
    "0.8.5.GA",
    "0.8.12",
    "0.9.0",
    "0.9.0.GA",
    "1.0.0",
    "1.0.0.GA",
]
LATEST_TEMPLATE = KNOWN_TEMPLATE_VERSIONS[-1]

STATUSES = {
    "Accepted": "https://linked.data.gov.au/def/reg-statuses/accepted",
    "Deprecated": "https://linked.data.gov.au/def/reg-statuses/deprecated",
    "Retired": "https://linked.data.gov.au/def/reg-statuses/retired",
    "Superseded": "https://linked.data.gov.au/def/reg-statuses/superceded",
    "Unstable": "https://linked.data.gov.au/def/reg-statuses/unstable",
    "Valid": "https://linked.data.gov.au/def/reg-statuses/valid",
    "Experimental": "https://linked.data.gov.au/def/reg-statuses/experimental",
    "Stable": "https://linked.data.gov.au/def/reg-statuses/stable",
    "Addition": "https://linked.data.gov.au/def/reg-statuses/addition",
    "Original": "https://linked.data.gov.au/def/reg-statuses/original",
    "Not Accepted": "https://linked.data.gov.au/def/reg-statuses/notAccepted",
    "Invalid": "https://linked.data.gov.au/def/reg-statuses/invalid",
    "Reserved": "https://linked.data.gov.au/def/reg-statuses/reserved",
    "Submitted": "https://linked.data.gov.au/def/reg-statuses/submitted",
}
VOCDERMODS = {
    "Direct": "https://linked.data.gov.au/def/reg-statuses/direct",
    "Extension": "https://linked.data.gov.au/def/reg-statuses/extension",
    "Subsetting & Extension": "https://linked.data.gov.au/def/reg-statuses/subsetting-and-extension",
    "None": "https://linked.data.gov.au/def/reg-statuses/none",
    "Not Applicable": "https://linked.data.gov.au/def/reg-statuses/not-applicable",
    "Relabelling": "https://linked.data.gov.au/def/reg-statuses/relabelling",
    "Subsetting": "https://linked.data.gov.au/def/reg-statuses/subsetting",
}


class ConversionError(Exception):
    pass


class ShaclValidationError(ConversionError):
    def __init__(self, message, graph: Graph):
        super().__init__(message)
        self.graph = graph


def load_workbook(
    file_path: Path | Workbook,
    error_format: TypeLiteral["python", "cmd", "json"] = "python",
) -> Workbook | str | None:
    if isinstance(file_path, Workbook):
        return file_path

    if not isinstance(
        file_path, SpooledTemporaryFile
    ) and not file_path.name.lower().endswith(tuple(EXCEL_FILE_ENDINGS)):
        error = ValueError(
            "Files for conversion to RDF must be Excel files ending .xlsx"
        )
        return return_error(error, error_format)
    return _load_workbook(filename=file_path, data_only=True)


def get_template_version(
    wb: Workbook, error_format: TypeLiteral["python", "cmd", "json"] = "python"
) -> str:
    # try 0.4.0, 0.5.0 & 0.6.x locations
    def find_version(wb: Workbook):
        try:
            if "Introduction" in wb.sheetnames:
                intro_sheet = wb["Introduction"]
                if intro_sheet["E4"].value is not None:  # 0.5.0, 0.6.x, 0.7.x, 0.8.x
                    return intro_sheet["E4"].value
                if intro_sheet["J11"].value is not None:  # 0.4.0
                    return intro_sheet["J11"].value

            # try 0.2.1 & 0.3.0 locations
            pi = wb["program info"]
            if pi["B2"].value is not None:
                return pi["B2"].value
            return None
        except Exception:
            return None

    version = find_version(wb)
    if version in KNOWN_TEMPLATE_VERSIONS:
        return version
    elif version is not None:
        error = ConversionError(
            f"The version of your template, {version}, is not supported"
        )
        return return_error(error, error_format)
    # if we get here, the template version is either unknown or can't be located
    error = ConversionError(
        "The version of the Excel template you are using cannot be determined"
    )
    return return_error(error, error_format)


def split_and_tidy_to_strings(s: str):
    s = str(s) if s is not None and not isinstance(s, str) else s
    # TODO: this may not work in list of things that contain commas. Need to consider revising
    # to allow comma-seperated values where it'll split in commas but not in things enclosed in quotes.
    if s == "" or s is None:
        return []
    else:
        return [x.strip() for x in re.split(r"[,\n]\s?", s.strip()) if x != ""]


def split_citations(s: object | None) -> list[str]:
    """Splits a Citation cell into individual citations.

    Each line holds one citation; blank lines between citations are ignored.
    Commas are kept, since bibliographic references routinely contain them."""
    if s is None:
        return []
    return [c.strip() for c in re.split(r"\r\n|\r|\n", str(s)) if c.strip() != ""]


def join_citations(citations: Iterable[Node]) -> str | None:
    """Joins citations into a Citation cell, sorted, one per line.

    split_citations reads the cell back into the same citations, in sorted order."""
    lines = sorted(str(c) for c in citations)
    return "\n".join(lines) if lines else None


def citation_literal(citation: str) -> Literal:
    """A standalone URL becomes an xsd:anyURI literal; anything else a plain string."""
    if re.fullmatch(r"https?://\S+", citation):
        return Literal(citation, datatype=XSD.anyURI)
    return Literal(citation)


def split_and_tidy_to_iris(s: str, prefixes, cs_iri=None):
    return [make_iri(ss, prefixes, cs_iri) for ss in split_and_tidy_to_strings(s)]


def string_is_http_iri(s: str) -> Tuple[bool, str]:
    # returns (True, None) if the string (sort of) is an IRI
    # returns (False, message) otherwise
    messages = []
    if not s.startswith("http"):
        messages.append(
            f"HTTP IRIs must start with 'http' or 'https'. Your value was '{s}'"
        )
        if ":" in s:
            messages.append(
                f"It looks like your IRI might contain a prefix, {s.split(':')[0] + ':'}, that could not be expanded. "
                "Check it's present in the Prefixes sheet of your workbook"
            )

    if len(messages) > 0:
        return False, " and ".join(messages)
    else:
        return True, ""


def all_strings_in_list_are_iris(l_: []) -> Tuple[bool, str]:
    messages = []
    if l_ is not None:
        for item in l_:
            r = string_is_http_iri(item)
            if not r[0]:
                messages.append(f"Item {item} failed with messages {r[1]}")

    if len(messages) > 0:
        return False, " and ".join(messages)
    else:
        return True, ""


def expand_namespaces(s: str, prefixes: dict[str, Namespace]) -> Union[URIRef, str]:
    for pre in prefixes.keys():
        if s.startswith(pre):
            return URIRef(s.replace(pre, prefixes[pre]))
    if s.startswith("http"):
        return URIRef(s)
    else:
        return s


def bind_namespaces(g: Graph, prefixes: dict[str, Namespace]):
    for pre, ns in prefixes.items():
        g.bind(pre.rstrip(":"), ns)


def string_from_iri(iri):
    s = str(iri.split("/")[-1].split("#")[-1])
    s = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", s)
    s = s.title()
    s = s.replace("-", " ")

    return s


def id_from_iri(iri):
    id = str(iri.split("/")[-1].split("#")[-1])
    return Literal(id, datatype=XSD.token)


def make_agent(agent_value, agent_role, prefixes, iri_of_subject) -> Graph:
    ag = Graph()
    iri = expand_namespaces(agent_value, prefixes)
    creator_iri_conv = string_is_http_iri(str(iri))
    if not creator_iri_conv[0]:
        iri = BNode()

    if "custodian" in str(agent_role) or "orcid" in iri:
        agent_type = SDO.Person
        url_email = SDO.email
    else:
        agent_type = SDO.Organization
        url_email = SDO.url

    ag.add((iri, RDF.type, agent_type))
    ag.add((iri, url_email, Literal("", datatype=XSD.anyURI)))
    ag.add((iri, SDO.name, Literal(string_from_iri(agent_value))))
    if agent_role in [
        DCTERMS.creator,
        DCTERMS.publisher,
        DCTERMS.rightsHolder,
        SDO.creator,
        SDO.publisher,
        SDO.copyrightHolder,
    ]:
        ag.add((iri_of_subject, agent_role, iri))
    else:
        qa = BNode()
        ag.add((iri_of_subject, PROV.qualifiedAttribution, qa))
        ag.add((qa, PROV.agent, iri))
        ag.add((qa, PROV.hadRole, agent_role))

    return ag


def make_iri(s: str, prefixes: dict[str, Namespace], namespace=None):
    iri = make_clean_str(s)
    iri = expand_namespaces(iri, prefixes)
    iri = (
        namespace + iri if not iri.startswith("http") and namespace is not None else iri
    )
    is_an_iri = string_is_http_iri(str(iri))
    if not is_an_iri[0]:
        raise ConversionError(is_an_iri[1])
    return iri


def add_top_concepts(g: Graph) -> Graph:
    """For every Concept that no other Concept indicat as being narrower than it, indicate that it is a top concept"""
    cs = None
    for x in g.subjects(RDF.type, SKOS.ConceptScheme):
        cs = x
    if cs is None:
        raise ValueError("The input graph declares no SKOS ConceptScheme")

    for c in g.subjects(RDF.type, SKOS.Concept):
        if not g.value(None, SKOS.narrower, c):
            g.add((c, SKOS.topConceptOf, cs))
            g.add((cs, SKOS.hasTopConcept, c))

    return g


def validate_with_profile(
    data_graph: Union[GraphLike, str, bytes],
    profile="vocpub-46",
    error_level=1,
    message_level=1,
    log_file=None,
):
    if profile not in profiles.PROFILES.keys():
        raise ValueError(
            f"The profile chosen for conversion must be one of '{', '.join(profiles.PROFILES.keys())}' "
            f"but you selected {profile}"
        )
    allow_warnings = True if error_level > 1 else False

    # validate the RDF file
    conforms, results_graph, results_text = pyshacl.validate(
        data_graph,
        shacl_graph=str(Path(__file__).parent / f"{profile}.ttl"),
        allow_warnings=allow_warnings,
    )

    logging_level = logging.INFO

    if message_level == 3:
        logging_level = logging.ERROR
    elif message_level == 2:
        logging_level = logging.WARNING

    if log_file:
        logging.basicConfig(
            level=logging_level, format="%(message)s", filename=log_file, force=True
        )
    else:
        logging.basicConfig(level=logging_level, format="%(message)s")

    info_list = []
    warning_list = []
    violation_list = []

    from rdflib.namespace import RDF, SH

    for report in results_graph.subjects(RDF.type, SH.ValidationReport):
        for result in results_graph.objects(report, SH.result):
            result_dict = {}
            for p, o in results_graph.predicate_objects(result):
                if p == SH.focusNode:
                    result_dict["focusNode"] = str(o)
                elif p == SH.resultMessage:
                    result_dict["resultMessage"] = str(o)
                elif p == SH.resultSeverity:
                    result_dict["resultSeverity"] = str(o)
                elif p == SH.sourceConstraintComponent:
                    result_dict["sourceConstraintComponent"] = str(o)
                elif p == SH.sourceShape:
                    result_dict["sourceShape"] = str(o)
                elif p == SH.value:
                    result_dict["value"] = str(o)
            result_message_formatted = log_msg(result_dict, log_file)
            result_message = log_msg(result_dict, "placeholder")
            if result_dict["resultSeverity"] == str(SH.Info):
                logging.info(result_message_formatted)
                info_list.append(result_message)
            elif result_dict["resultSeverity"] == str(SH.Warning):
                logging.warning(result_message_formatted)
                warning_list.append(result_message)
            elif result_dict["resultSeverity"] == str(SH.Violation):
                logging.error(result_message_formatted)
                violation_list.append(result_message)

    if error_level == 3:
        error_messages = violation_list
    elif error_level == 2:
        error_messages = warning_list + violation_list
    else:  # error_level == 1
        error_messages = info_list + warning_list + violation_list

    if len(error_messages) > 0:
        raise ConversionError(
            f"The file you supplied is not valid according to the {profile} profile."
        )


def log_msg(result: Dict, log_file: str) -> str:
    from rdflib.namespace import SH

    formatted_msg = ""
    message = f"""Validation Result in {result["sourceConstraintComponent"].split(str(SH))[1]} ({result["sourceConstraintComponent"]}):
\tSeverity: sh:{result["resultSeverity"].split(str(SH))[1]}
\tSource Shape: <{result["sourceShape"]}>
\tFocus Node: <{result["focusNode"]}>
\tValue Node: <{result.get("value", "")}>
\tMessage: {result["resultMessage"]}
"""
    if result["resultSeverity"] == str(SH.Info):
        formatted_msg = (
            f"INFO: {message}"
            if log_file
            else Fore.BLUE + "INFO: " + Style.RESET_ALL + message
        )
    elif result["resultSeverity"] == str(SH.Warning):
        formatted_msg = (
            f"WARNING: {message}"
            if log_file
            else Fore.YELLOW + "WARNING: " + Style.RESET_ALL + message
        )
    elif result["resultSeverity"] == str(SH.Violation):
        formatted_msg = (
            f"VIOLATION: {message}"
            if log_file
            else Fore.RED + "VIOLATION: " + Style.RESET_ALL + message
        )
    return formatted_msg


def make_clean_str(s: str):
    chars = "*{}[]()>+!$ %&"
    for c in chars:
        s = s.replace(c, "")

    return s


def xl_hyperlink(cell, s: str | Node):
    cell.value = str(s)
    cell.hyperlink = str(s)
    cell.style = "Hyperlink"


def fill_cell_with_list_of_curies(
    cell_id: str, ws: Worksheet, g: Graph, subj: URIRef, pred: URIRef
):
    xs = []
    for x in g.objects(subject=subj, predicate=pred):
        xs.append(x)
    ws[cell_id] = ",\n".join([g.namespace_manager.curie(z) for z in xs])
    ws[cell_id].font = Font(size=14)


def return_error(
    error, error_output_format: TypeLiteral["python", "cmd", "json"] = "python"
) -> str | None:
    if error_output_format == "python":
        raise error

    if isinstance(error, ShaclValidationError):
        error_message = "RDF Validation Error"
        error_body = format_shacl_error(error.graph, error_output_format)
    else:
        error_message = type(error).__name__
        error_body = str(error)

    if error_output_format == "json":
        return json.dumps(
            {
                "error": error_message,
                "message": error_body,
            }
        )
    elif error_output_format == "cmd":
        print(f"ERROR: {error_message}")
        print(error_body)
    return None


def format_shacl_error(
    error_graph: Graph, output_format: TypeLiteral["python", "cmd", "json"] = "python"
) -> Graph | str | list:
    if output_format == "python":
        return error_graph
    else:
        individual_results = []
        for vr in error_graph.subjects(RDF.type, SH.ValidationResult):
            fn = None
            m = None
            for p, o in error_graph.predicate_objects(vr):
                if p == SH.focusNode:
                    fn = o
                elif p == SH.resultMessage:
                    m = o
            individual_results.append((fn, m))
        if output_format == "cmd":
            s = f"No. of errors: {len(individual_results)}\n\n"
            for fn, m in individual_results:
                s += f"* {fn}:\n\t{m}\n\n"
            return s
        else:  # json
            return individual_results


def get_lookup(sheet: Worksheet, column_letter, starting_row):
    lookup = []
    i = starting_row
    while True:
        v = sheet[f"{column_letter}{i}"].value
        if v is None:
            return lookup
        lookup.append(v)
        i += 1
