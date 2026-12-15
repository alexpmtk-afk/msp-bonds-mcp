"""Atomic security-balance, journal and review batch preparation.

Pure internal adapter. Reuses the existing audit sheet schema and typed
append builder. No execution, approvals, or external reference fetching.
The exact before/after fingerprints support read-only outcome recovery.
"""
from collections import Counter, defaultdict
from copy import deepcopy
import re

from .cash_balance_batch import JOURNAL, CONTROL, HEADERS, _snapshot, _request, canonical, _time
from .native_account_runtime import MAX_SHEET_ROWS
from .record_reconciliation import payload_hash
from .security_balance_audit import TABLE
from .security_balance_plan import plan_security_balances, VERSION, VERIFIED_STATUS, HEADER
from .structured_append_batch import MAX_BATCH_ROWS, MAX_WORKBOOK_CELLS, build_structured_append_batch
from .structured_target_snapshot import capacity_preview

SCHEMA = 'security-balance-companion-v1'
PENDING = 'ПОДЛЕЖИТ СВЕРКЕ'
VERIFIED = 'ПЕРЕЧИТАНО: СОВПАДАЕТ'
MAX_REVIEW_ROWS = 500
PID = re.compile(r'[a-f0-9]{32}\Z')
DIGEST = re.compile(r'[a-f0-9]{64}\Z')
REASON = re.compile(r'[A-Z_]{1,100}\Z')


def _fingerprint(tab, sid, n, rows):
    return {'sheet_id': sid, 'grid_rows': n,
            'snapshot_digest': payload_hash({'grid': (sid,n,len(HEADERS[tab])),
                                            'header': list(HEADERS[tab]), 'rows': rows})}


def _binding(targets, companions):
    capacity_preview(targets)
    if set(companions) != {JOURNAL, CONTROL}:
        raise ValueError('COMPANION_SNAPSHOTS_REQUIRED')
    all_grids = dict(targets) | dict(companions)
    versions = {(s['snapshot_version'],s['snapshot_modified']) for s in all_grids.values()}
    ids = {s['sheet_id'] for s in all_grids.values()}
    if len(versions) != 1 or len(ids) != len(all_grids):
        raise ValueError('CROSS_TAB_BINDING_REQUIRED')
    binding = {t: {k:s[k] for k in ('sheet_id','grid_rows','snapshot_digest')}
               for t,s in targets.items()}
    for tab,s in companions.items():
        fp = _fingerprint(tab,s['sheet_id'],s['grid_rows'],_snapshot(tab,s))
        if fp['snapshot_digest'] != s['snapshot_digest']:
            raise ValueError('COMPANION_FINGERPRINT_MISMATCH')
        binding[tab] = fp
    return binding, next(iter(versions))


def _companion_append(tab,s,rows):
    old = _snapshot(tab,s)
    last = max((i+1 for i,r in enumerate(old) if any(v is not None for v in r)),default=0)
    growth = max(0,last+len(rows)-len(old))
    n = s['grid_rows']+growth
    if n > MAX_SHEET_ROWS:
        raise ValueError('COMPANION_ROW_LIMIT')
    final = old+[[None]*len(HEADERS[tab]) for _ in range(growth)]
    final[last:last+len(rows)] = canonical(tab,rows)
    requests=[]
    if growth:
        requests.append({'appendDimension':{'sheetId':s['sheet_id'],'dimension':'ROWS','length':growth}})
    if rows:
        requests.append(_request(tab,s,rows))
    return requests, final, growth


def build_security_audit_batch(audit,references,targets,companions,*,workbook_grid_cells,
                               batch_id,approval_id,started,finished):
    """Plan one bounded append, including exact source provenance and review.

    All pending review observations have deterministic IDs; already recorded
    issues are not reopened or duplicated. Journal counts describe only the
    current batch, not the entire report. Nothing is marked fully imported.
    """
    if not all(isinstance(v,str) and PID.fullmatch(v) for v in (batch_id,approval_id)):
        raise ValueError('APPROVAL_ID_INVALID')
    start,end=_time(started),_time(finished)
    if end<start:
        raise ValueError('TIME_ORDER')
    day=end.date().isoformat()
    before,version=_binding(targets,companions)
    known=sum(s['grid_rows']*len(s['header']) for s in (dict(targets)|dict(companions)).values())
    if type(workbook_grid_cells) is not int or not known<=workbook_grid_cells<=MAX_WORKBOOK_CELLS:
        raise ValueError('COMPLETE_WORKBOOK_CAPACITY_REQUIRED')
    old_journal=_snapshot(JOURNAL,companions[JOURNAL])
    if any(r[6]==TABLE and r[15]==PENDING for r in old_journal):
        raise ValueError('PREVIOUS_SECURITY_JOURNAL_PENDING')
    if any(r[0]==batch_id for r in old_journal):
        raise ValueError('JOURNAL_BATCH_ID_REUSED')
    old_control={}
    for r in _snapshot(CONTROL,companions[CONTROL]):
        if not any(v is not None for v in r):
            continue
        if not isinstance(r[0],str) or r[0] in old_control:
            raise ValueError('CONTROL_KEY_INVALID')
        old_control[r[0]]=r
    p=plan_security_balances(audit,references,existing_rows=targets[TABLE]['existing_rows'],
                             snapshot_complete=True)
    if p.get('status')!='SECURITY_BALANCE_PROPOSAL_ONLY':
        raise ValueError('SECURITY_PROPOSAL_REQUIRED')
    groups={g['candidate_group_id']:g for g in audit['audit']}
    by_doc=defaultdict(Counter)
    refs=set()
    def count(sha,locator,action):
        if (not DIGEST.fullmatch(sha) or not isinstance(locator,str) or not locator
                or len(locator)>4096 or (sha,locator) in refs):
            raise ValueError('SOURCE_REFERENCE_INVALID_OR_DUPLICATE')
        refs.add((sha,locator));by_doc[sha][action]+=1
    additions=[]
    for proposal in p['proposals'][:MAX_BATCH_ROWS]:
        c=proposal['cells']|{'Дата импорта':day,'Статус проверки':VERIFIED_STATUS}
        primary=(c['SHA-256 отчёта'],c['Источник в отчёте'])
        sources=proposal['source_observations']
        if primary not in sources:
            raise ValueError('PRIMARY_SOURCE_MISSING')
        for sha,loc in sources:
            count(sha,loc,'ADD' if (sha,loc)==primary else 'MATCH')
        additions.append([c[k] for k in HEADER])
    controls=[]
    remaining_review=0
    known_review=0
    for hold in sorted(p['holds'],key=lambda x:x['group_id']):
        reason=hold['reason']
        if not REASON.fullmatch(reason):
            raise ValueError('REVIEW_REASON_INVALID')
        g=groups[hold['group_id']]
        if hold['observations']!=len(g['observations']):
            raise ValueError('HELD_OBSERVATION_COUNT_MISMATCH')
        for obs in g['observations']:
            sha,loc=obs['source_sha256'],obs['locator']
            issue=payload_hash({'table':TABLE,'source':(sha,loc),'group':hold['group_id'],'reason':reason})
            # No business record key has been approved for a held observation.
            row=[issue,batch_id,TABLE,None,sha,loc,reason,None,None,None,'ОТКРЫТО',day,None,None]
            if issue in old_control:
                if old_control[issue][2:7]!=row[2:7]:
                    raise ValueError('CONTROL_KEY_CONFLICT')
                known_review+=1
                continue
            if len(controls)>=MAX_REVIEW_ROWS:
                remaining_review+=1
                continue
            count(sha,loc,'REVIEW')
            controls.append(row)
    journals=[]
    for sha,c in sorted(by_doc.items()):
        journals.append([batch_id,sha,started,finished,VERSION,SCHEMA,TABLE,
                         sum(c.values()),c['ADD'],c['MATCH'],0,0,0,
                         f"ЧАСТИЧНО: ОСТАТКИ БУМАГ; НА ПРОВЕРКЕ={c['REVIEW']}",
                         approval_id,PENDING])
    # Validate that the selected page and every new issue have journal coverage.
    if sum(c['ADD'] for c in by_doc.values())!=len(additions) or sum(c['REVIEW'] for c in by_doc.values())!=len(controls):
        raise ValueError('JOURNAL_COUNTS_MISMATCH')
    base=build_structured_append_batch(targets,{TABLE:additions},workbook_grid_cells=workbook_grid_cells)
    # Reserve room for all currently admitted records, not just the first page.
    total_growth=capacity_preview(targets,{TABLE:len(p['proposals'])})['tables'][TABLE]
    if not total_growth['within_supported_grid_limit']:
        raise ValueError('TARGET_ROW_LIMIT')
    all_cells=workbook_grid_cells+total_growth['additional_grid_rows_needed']*len(HEADER)
    control_old=_snapshot(CONTROL,companions[CONTROL])
    control_last=max((i+1 for i,r in enumerate(control_old) if any(v is not None for v in r)),default=0)
    all_control_growth=max(0,control_last+len(controls)+remaining_review-len(control_old))
    if companions[CONTROL]['grid_rows']+all_control_growth>MAX_SHEET_ROWS:
        raise ValueError('COMPANION_ROW_LIMIT')
    all_cells+=all_control_growth*len(HEADERS[CONTROL])
    requests=list(base['requests']);expected={t:{k:e[k] for k in ('sheet_id','grid_rows','snapshot_digest')}
                                             for t,e in base['expected'].items()}
    growth_cells=0
    marker=None
    for tab,rows in ((CONTROL,controls),(JOURNAL,journals)):
        req,final,growth=_companion_append(tab,companions[tab],rows)
        requests.extend(req)
        n=companions[tab]['grid_rows']+growth
        expected[tab]=_fingerprint(tab,companions[tab]['sheet_id'],n,final)
        growth_cells+=growth*len(HEADERS[tab])
        if tab==JOURNAL and rows:
            all_cells+=growth*len(HEADERS[JOURNAL])
            first=max(i for i,r in enumerate(final) if r[0]==batch_id)+1-len(rows)
            if final[first:first+len(rows)]!=canonical(JOURNAL,rows):
                raise ValueError('JOURNAL_SUFFIX_NOT_PROVEN')
            for i in range(first,first+len(rows)):
                final[i][15]=VERIFIED
            marker={'start_row_index':first+1,'row_count':len(rows),
                    'verified_fingerprint':_fingerprint(tab,companions[tab]['sheet_id'],n,final)}
    after_cells=base['workbook_cells_after']+growth_cells
    if max(all_cells,after_cells)>MAX_WORKBOOK_CELLS:
        raise ValueError('WORKBOOK_CELL_LIMIT')
    return {'status':'SECURITY_AUDIT_BATCH_PREPARED_ONLY' if requests else 'NO_CHANGES',
            'requests':requests,'before':before,'expected':expected,
            'snapshot_version':version[0],'snapshot_modified':version[1],
            'journal_marker':marker,'rows_to_add':len(additions),'review_rows':len(controls),
            'journal_rows':len(journals),'remaining_candidate_rows':len(p['proposals'])-len(additions),
            'remaining_review_rows':remaining_review,'already_recorded_reviews':known_review,
            'workbook_cells_before':workbook_grid_cells,'workbook_cells_after':after_cells,
            'write_authorized':False,'import_ready':False}


def inspect_security_audit_batch(batch,targets,companions,*,workbook_grid_cells):
    """Read-only reconciliation of an exact earlier batch, never replay."""
    out={'retry_allowed':False,'write_authorized':False,'import_ready':False}
    try:
        if batch['status']!='SECURITY_AUDIT_BATCH_PREPARED_ONLY':
            raise ValueError('PREPARED_BATCH_REQUIRED')
        actual,_=_binding(targets,companions)
        if actual==batch['before'] and workbook_grid_cells==batch['workbook_cells_before']:
            return out|{'status':'NOT_APPLIED','readback_matches':False}
        if workbook_grid_cells!=batch['workbook_cells_after']:
            raise ValueError('WORKBOOK_CAPACITY_CHANGED')
        if actual==batch['expected']:
            return out|{'status':'DATA_VERIFIED_JOURNAL_PENDING','readback_matches':True}
        verified=deepcopy(batch['expected'])
        verified[JOURNAL]=batch['journal_marker']['verified_fingerprint']
        if actual==verified:
            return out|{'status':'ALREADY_VERIFIED','readback_matches':True}
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        pass
    return out|{'status':'OUTCOME_REVIEW_REQUIRED','readback_matches':False}


def prepare_security_journal_marker(batch,targets,companions,*,workbook_grid_cells):
    """Prepare a separate exact marker request only after full readback.

    No financial rows are replayed. A locally approved executor must verify
    the current binding again before using this request.
    """
    state=inspect_security_audit_batch(batch,targets,companions,
                                      workbook_grid_cells=workbook_grid_cells)
    if state['status']!='DATA_VERIFIED_JOURNAL_PENDING':
        return state|{'requests':[]}
    marker=batch['journal_marker']
    s=companions[JOURNAL]
    first,n=marker['start_row_index'],marker['row_count']
    if (type(first) is not int or type(n) is not int or first<1 or n<1
            or first+n>s['grid_rows']):
        raise ValueError('JOURNAL_MARKER_RANGE_INVALID')
    rows=_snapshot(JOURNAL,s)
    if any(r[6]!=TABLE or r[15]!=PENDING for r in rows[first-1:first-1+n]):
        raise ValueError('JOURNAL_MARKER_NOT_PROVEN')
    final=deepcopy(rows)
    for r in final[first-1:first-1+n]:
        r[15]=VERIFIED
    if _fingerprint(JOURNAL,s['sheet_id'],s['grid_rows'],final)!=marker['verified_fingerprint']:
        raise ValueError('JOURNAL_MARKER_FINGERPRINT_MISMATCH')
    return state|{'status':'JOURNAL_MARKER_PREPARED_ONLY','requests':[{'updateCells':{
        'range':{'sheetId':s['sheet_id'],'startRowIndex':first,'endRowIndex':first+n,
                 'startColumnIndex':15,'endColumnIndex':16},
        'rows':[{'values':[{'userEnteredValue':{'stringValue':VERIFIED}}]} for _ in range(n)],
        'fields':'userEnteredValue'}}]}
