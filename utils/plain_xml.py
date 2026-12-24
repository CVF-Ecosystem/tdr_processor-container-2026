"""Parse the XML parts of an Excel file, refusing what a workbook never contains."""
from xml.etree import ElementTree

ParseError = ElementTree.ParseError


def parse(raw):
    """Root element. Document types and entities can expand without limit, so none is accepted.

    A NUL byte means UTF-16 or UTF-32, where a search for the markers would find nothing.
    """
    if b"\0" in raw or b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError("Tệp Excel có nội dung XML không hợp lệ.")
    return ElementTree.fromstring(raw)  # nosec B314 - no document type can reach the parser
