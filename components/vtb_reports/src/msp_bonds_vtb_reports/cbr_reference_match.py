"""Local comparison with complete reported CBR publication snapshots.

Publication-day data is an observation, not an interval of validity. Do not
derive issuer legal class from CFI, name, or registration-number heuristics.
Historical gaps remain explicit. No external request includes a portfolio ISIN.
"""
from collections import Counter, defaultdict
from datetime import date
import re

from . import cbr_reference_archive as cbr
from .record_reconciliation import payload_hash
from .security_scope_review import review_security_scope
from .security_balance_audit import _isin

MAX_PUBLICATIONS=100
HEX=re.compile(r'[a-f0-9]{64}\Z')
VERSION='cbr-publication-match-v1'
IDENTITY=('cbr_id','registration','cfi','currency','inn','ogrn','issuer','issuer_country')


def _day(value):
    if not isinstance(value,str) or date.fromisoformat(value).isoformat()!=value:
        raise ValueError('DATE_REQUIRED')
    return value


def resolve_publication_identity(rows, registrations=()):
    """Review one ISIN at one publication day; retain all source evidence.

    CBR identifies issues by ISIN plus registration number. Missing values
    may complement the same issue but never join different issues. No class
    or historical validity is inferred. No normalization beyond whitespace.
    """
    registrations={x.strip() for x in registrations if isinstance(x,str) and x.strip()}
    if not rows:
        return 'ABSENT', [], {}
    if len(registrations)>1:
        return 'NATIVE_REGISTRATION_CONFLICT', [], {}
    selected=list(rows)
    if registrations:
        selected=[r for r in rows if r.get('registration') in registrations]
        if not selected:
            return 'REGISTRATION_NOT_CONFIRMED', [], {}
    # Without a native number, more than one explicit registration remains
    # ambiguous; a row without registration cannot prove which issue it is.
    keys={(r.get('registration'),r.get('cbr_id')) for r in selected}
    if len(keys)>1:
        return 'MULTIPLE_ISSUE_IDENTITIES', selected, {}
    merged={}
    for field in IDENTITY:
        values={r[field] for r in selected if r.get(field) not in (None,'')}
        if len(values)>1:
            return 'CONTRADICTORY_FIELDS', selected, {}
        merged[field]=next(iter(values),None)
    if not merged['registration'] or not merged['cbr_id']:
        return 'REGISTRATION_NOT_CONFIRMED', selected, {}
    return 'COMPATIBLE_IDENTITY',selected,merged


def compare_publications(audit,publications):
    """Match exact identifiers; record earlier and later evidence separately.

    Only results from the local cache/parser may be supplied by the internal
    runtime. Unavailable or conflicting publications remain gaps. A later
    publication must not backdate the instrument class.
    """
    def blocked(reason):
        return {'status':'CBR_COMPARISON_BLOCKED','reason':reason,
                'write_authorized':False,'import_ready':False}
    try:
        scope=review_security_scope(audit)
        if scope.get('status')!='SECURITY_SCOPE_REVIEW_ONLY':
            return blocked('NATIVE_AUDIT_REQUIRED')
        if not hasattr(publications,'__iter__') or isinstance(publications,(str,bytes,dict)):
            return blocked('PUBLICATION_LIMIT')
        wanted={x['isin'] for x in scope['worklist']}
        dates={}
        index=defaultdict(lambda:defaultdict(list))
        skipped=Counter()
        for number,p in enumerate(publications,1):
            if number>MAX_PUBLICATIONS:
                return blocked('PUBLICATION_LIMIT')
            day=_day(p['publication_date'])
            status=p.get('status')
            if status in ('CBR_CACHE_MISS','CBR_PUBLICATION_VERSION_CONFLICT','CBR_PUBLICATION_UNAVAILABLE'):
                if day in dates:
                    return blocked('DUPLICATE_PUBLICATION_DATE')
                dates[day]=None;skipped[status]+=1
                continue
            if (status!='CBR_PUBLICATION_REPORTED_ONLY'
                    or p.get('historical_validity_verified') is not False
                    or p.get('corporate_scope_verified') is not False
                    or p.get('write_authorized') is not False
                    or p.get('import_ready') is not False):
                return blocked('REPORTED_PUBLICATION_REQUIRED')
            digest=p.get('artifact_sha256')
            if not isinstance(digest,str) or not HEX.fullmatch(digest) or day in dates:
                return blocked('PUBLICATION_IDENTITY_CONFLICT')
            records=p.get('records')
            if (not isinstance(records,list) or len(records)>cbr.MAX_ROWS
                    or p.get('counts',{}).get('reported_rows')!=len(records)):
                return blocked('PUBLICATION_ROW_COUNT')
            dates[day]=digest
            seen=set()
            for row in records:
                metadata={'source','source_url','publication_date','artifact_sha256','locator'}
                allowed=(set(cbr.FIELDS)|metadata, set(cbr.FIELDS_WITH_SHORT_NAME)|metadata)
                if (set(row) not in allowed
                        or row['source']!='CBR' or row['publication_date']!=day
                        or row['artifact_sha256']!=digest
                        or cbr._archive_date(row['source_url'])!=day
                        or not isinstance(row['locator'],str) or not row['locator']
                        or row['locator'] in seen):
                    return blocked('PUBLICATION_ROW_BINDING')
                seen.add(row['locator'])
                isin=_isin(row['isin'])
                if isin in wanted:
                    if any(row.get(k) is not None and not isinstance(row.get(k),str)
                           for k in (*IDENTITY,'issuer_short_name')):
                        return blocked('REFERENCE_FIELD_TYPE')
                    index[isin][day].append(row.copy())
        days=sorted(dates)
        groups={g['candidate_group_id']:g for g in audit['audit']}
        decisions=[]
        coverage=defaultdict(list)
        observation_days=set()
        identity_resolution_counts=Counter()
        counts=Counter()
        observation_counts=Counter()
        for item in scope['worklist']:
            isin=item['isin']
            for g in item['groups']:
                source=groups[g['group_id']]
                source_days={_day(x['identity']['date']) for x in source['observations']}
                if len(source_days)!=1:
                    return blocked('GROUP_DATE_CONFLICT')
                day=next(iter(source_days))
                before=next((d for d in reversed(days) if d<=day),None)
                after=next((d for d in days if d>day),None)
                # Compare the nearest publication, not the nearest matching
                # row. Missing or conflicting newer archives are not hidden.
                matches=index[isin].get(before,[])
                later=index[isin].get(after,[])
                # Only same-group source numbers, not a later depot statement,
                # may narrow an ambiguous issue. Keep all original candidates.
                native_registrations={x.get('reported_registration') for x in source['observations'] if x.get('reported_registration')}
                resolution,selected,merged=resolve_publication_identity(matches,native_registrations)
                identity_resolution_counts[resolution]+=1
                if before is None:
                    reason='NO_PUBLICATION_ON_OR_BEFORE_DATE'
                elif dates[before] is None:
                    reason='NEAREST_PUBLICATION_UNAVAILABLE'
                elif not matches:
                    reason='ISIN_NOT_REPORTED_IN_NEAREST_PUBLICATION'
                elif resolution in ('NATIVE_REGISTRATION_CONFLICT','MULTIPLE_ISSUE_IDENTITIES','CONTRADICTORY_FIELDS'):
                    reason='PUBLICATION_IDENTITY_CONFLICT'
                elif resolution!='COMPATIBLE_IDENTITY':
                    reason='PUBLICATION_REGISTRATION_UNCONFIRMED'
                elif before==day:
                    reason='SAME_DATE_IDENTITY_REPORTED'
                else:
                    reason='EARLIER_IDENTITY_REPORTED'
                counts[reason]+=1
                observation_counts[reason]+=len(source['observations'])
                observation_days.add(day)
                coverage[isin].append(reason)
                decisions.append({'group_id':g['group_id'],'isin':isin,'date':day,
                                  'status':reason,'structural_status':g['structural_status'],
                                  'publication_on_or_before':before,'publication_after':after,
                                  'earlier_or_same_day_evidence':sorted(matches,key=lambda r:r['locator']),
                                  'later_evidence':sorted(later,key=lambda r:r['locator']),
                                  'identity_resolution':resolution,
                                  'selected_evidence':sorted(selected,key=lambda r:r['locator']),
                                  'reported_identity_fields':merged})
        if len(decisions)!=audit['candidate_groups'] or sum(observation_counts.values())!=audit['observations']:
            return blocked('GROUP_COVERAGE')
        # Disjoint per-ISIN categories across all source snapshot dates.
        # A match anywhere is not equivalent to evidence at each report date.
        if len(coverage)!=audit['unique_isins']:
            return blocked('ISIN_COVERAGE')
        isin_counts=Counter()
        scope_counts=defaultdict(Counter)
        source_scope={x['isin']:x['status'] for x in scope['worklist']}
        matched={'SAME_DATE_IDENTITY_REPORTED','EARLIER_IDENTITY_REPORTED'}
        for isin,reasons in coverage.items():
            available=bool(index[isin])
            if 'PUBLICATION_IDENTITY_CONFLICT' in reasons:
                category='IDENTITY_CONFLICT_AT_SELECTED_DATE'
            elif all(r in matched for r in reasons):
                category='IDENTITY_REPORTED_AT_OR_BEFORE_ALL_DATES'
            elif any(r in matched for r in reasons):
                category='IDENTITY_REPORTED_AT_OR_BEFORE_SOME_DATES'
            elif 'PUBLICATION_REGISTRATION_UNCONFIRMED' in reasons:
                category='REGISTRATION_NOT_CONFIRMED_AT_SELECTED_DATE'
            elif available:
                category='IDENTITY_REPORTED_ONLY_OUTSIDE_SELECTED_EARLIER_DATES'
            elif any(r in ('NEAREST_PUBLICATION_UNAVAILABLE','NO_PUBLICATION_ON_OR_BEFORE_DATE') for r in reasons):
                category='PUBLICATION_COVERAGE_INCOMPLETE'
            else:
                category='ISIN_NOT_REPORTED_IN_SELECTED_AVAILABLE_PUBLICATIONS'
            isin_counts[category]+=1
            scope_counts[source_scope[isin]][category]+=1
        return {'status':'CBR_IDENTITY_COMPARISON_ONLY','version':VERSION,
                'unique_isins':len(coverage),'isins_found_in_any_selected_publication':sum(bool(index[k]) for k in coverage),
                'isin_coverage':dict(isin_counts),'isin_coverage_by_source_scope':{k:dict(v) for k,v in scope_counts.items()},
                'snapshot_date_count':len(observation_days),
                'snapshot_date_min':min(observation_days,default=None),'snapshot_date_max':max(observation_days,default=None),
                'publications_available':sum(v is not None for v in dates.values()),
                'identity_resolution_counts':dict(identity_resolution_counts),
                'publication_gaps':dict(skipped),'groups':len(decisions),
                'observations':sum(observation_counts.values()),
                'group_dispositions':dict(counts),'observation_dispositions':dict(observation_counts),
                # Preserve all selected-publication identities for registration
                # research, separately from dated group-level comparison.
                'private_registration_evidence':{isin: [
                    {'registration':r['registration'],'publication_date':day,
                     'artifact_sha256':r['artifact_sha256'],'locator':r['locator']}
                    for day,rows in sorted(index[isin].items())
                    for r in sorted(rows,key=lambda x:x['locator'])
                    if r['registration']]
                    for isin in sorted(wanted)},
                'decisions':sorted(decisions,key=lambda d:d['group_id']),
                'historical_validity_verified':False,'corporate_scope_verified':False,
                'business_keys_approved':0,'write_authorized':False,'import_ready':False}
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        return blocked('INVALID_PUBLICATION_OR_AUDIT')


def summarize_comparison(result):
    return {k:v for k,v in result.items() if k not in ('decisions','private_registration_evidence')}
