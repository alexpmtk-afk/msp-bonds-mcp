"""Integrated, bounded reference review for native security observations.

Run inside the existing local operation guard. The caller must supply a fresh
audit, a dedicated initialized cache and an index discovered on the official
CBR page. No remote write or corporate-class decision is authorized.
"""
from bisect import bisect_right
from datetime import date
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError
from openpyxl.utils.exceptions import InvalidFileException

from . import cbr_reference_cache as cache
from .cbr_reference_match import compare_publications, summarize_comparison
from .security_scope_review import review_security_scope

MAX_INDEX=500
MAX_RUN_PUBLICATIONS=24


def select_publications(audit,publications,*,today):
    """Select nearest dated publications on either side of observed dates."""
    if type(today) is not date:
        raise ValueError('REFERENCE_CLOCK_REQUIRED')
    scope=review_security_scope(audit)
    if scope.get('status')!='SECURITY_SCOPE_REVIEW_ONLY':
        raise ValueError('NATIVE_AUDIT_REQUIRED')
    if not isinstance(publications,(list,tuple)) or len(publications)>MAX_INDEX:
        raise ValueError('PUBLICATION_INDEX_LIMIT')
    by_day={}
    for p in publications:
        day,url=cache._publication(p,today)
        if day in by_day:
            raise ValueError('DUPLICATE_PUBLICATION_DATE')
        by_day[day]={'publication_date':day,'url':url}
    days=sorted(by_day)
    snapshot_days=set()
    for g in audit['audit']:
        for obs in g['observations']:
            raw=obs['identity']['date']
            if not isinstance(raw,str) or date.fromisoformat(raw).isoformat()!=raw or raw>today.isoformat():
                raise ValueError('SNAPSHOT_DATE_INVALID')
            snapshot_days.add(raw)
    chosen=set()
    for d in snapshot_days:
        i=bisect_right(days,d)
        if i:
            chosen.add(days[i-1])
        if i<len(days):
            chosen.add(days[i])
    if len(chosen)>MAX_RUN_PUBLICATIONS:
        raise ValueError('REFERENCE_REVIEW_BATCH_LIMIT')
    return [by_day[d] for d in sorted(chosen)]


def review_cached_references(audit,publications,*,db,today,allow_download=False):
    """One bounded run, processing a publication at a time.

    Explicit internal download mode only. Default is cache-only. No ISIN,
    account or portfolio fields are included in network request arguments.
    Download errors are distinguished from evidence conflicts and missing rows.
    """
    if type(allow_download) is not bool:
        raise ValueError('DOWNLOAD_MODE_INVALID')
    selected=select_publications(audit,publications,today=today)
    errors=[]
    publication_summary=[]
    def results():
        for pub in selected:
            try:
                if allow_download:
                    r=cache.get_or_fetch_publication(db,pub,today=today)
                else:
                    r=cache.load_publication(db,pub,today=today)
            except (OSError,ValueError,TypeError,KeyError,RuntimeError,ArithmeticError,
                    BadZipFile, ParseError, InvalidFileException) as exc:
                errors.append({'publication_date':pub['publication_date'],
                               'error_type':type(exc).__name__})
                r={'status':'CBR_PUBLICATION_UNAVAILABLE',
                   'publication_date':pub['publication_date']}
            # Public publication metadata only, no matched portfolio IDs.
            publication_summary.append({'publication_date':pub['publication_date'],
                'status':r.get('status'),'reported_rows':r.get('counts',{}).get('reported_rows')})
            yield r
    comparison=compare_publications(audit,results())
    return summarize_comparison(comparison)|{
        'selected_publications':len(selected),
        'downloads_allowed':allow_download,
        'publication_errors':errors,
        'publication_summary':publication_summary,
        'write_authorized':False,'import_ready':False,
    }
