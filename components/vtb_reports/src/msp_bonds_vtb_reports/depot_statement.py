"""Unified read-only dispatch for known depository statement formats."""
from .depot_pdf import parse_depot_pdf
from .depot_xlsx import parse_depot_xlsx


def parse_depot_statement(data):
    """Route by byte signature, not filename; fail closed on unknown layouts."""
    if isinstance(data,bytes):
        if b'%PDF-' in data[:1024]:
            return parse_depot_pdf(data)
        if data.startswith(b'PK'):
            result=parse_depot_xlsx(data)
            result['source_format']='XLSX'
            return result
    return {'status':'NEEDS_REVIEW','reason':'UNSUPPORTED_FORMAT','positions':[],'write_authorized':False}
