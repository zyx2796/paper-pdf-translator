"""pdftrans: terminology-locked, segment-aligned scientific translation.

    ingest   parse a PDF into segments (S001..), glossary and translation chunks
    apply    restore protected spans, run the checks, render bilingual output
    verify   run the checks only
    validate check result.json against the case contract

The parser is vendored from paper-pdf-reader (same author) and keeps its
page/bbox provenance, so every translated sentence can be pointed back at the
exact paragraph of the PDF.
"""

__version__ = "1.0.0"
