"""Pure, bounded cash-balance batch and atomic companion audit rows.

This module cannot contact Google. Its request is for a future scoped executor
under the existing one-time approval. No report is marked fully imported.
The journal explicitly records pending readback, not a fictional success.
"""
from collections import Counter, defaultdict
from datetime import datetime
import re
from .cash_balance_plan import HEADER, TABLE, VERSION, DIGEST, KEY, _day, _numeric_safe, _numeric_text
from .record_reconciliation import payload_hash

JOURNAL='Журнал загрузок'
CONTROL='Контроль данных'
HEADERS={TABLE:HEADER,JOURNAL:('ID загрузки','SHA-256 отчёта','Начало обработки','Конец обработки','Версия парсера','Версия схемы','Вкладка','Прочитано','Добавлено','Совпало','Дополнено пропусков','Конфликты','Ошибки','Статус','ID согласования','Результат перечитывания'),CONTROL:('ID проверки','ID загрузки','Вкладка','Ключ записи','SHA-256 отчёта','Источник в отчёте','Тип проблемы','Поле','Прежнее значение','Новое значение','Статус','Дата обнаружения','Решение','Дата решения')}
SCHEMA='cash-balance-batch-v1'
AMOUNT_IDX=HEADER.index('Сумма')
COUNTS=set(range(7,13))


def canonical(tab, rows):
    """Strict typed full-grid values; no formulas or silently coerced numbers."""
    out=[]
    for r in rows:
        if not isinstance(r,(list,tuple)) or len(r)>len(HEADERS[tab]):raise ValueError('ROW_WIDTH')
        c=[]
        for i,v in enumerate(r):
            if v is None or v=='':c.append(None);continue
            if tab==TABLE and i==AMOUNT_IDX:
                c.append({'decimal':_numeric_text(v)})
            elif tab==JOURNAL and i in COUNTS:
                if type(v) not in (int,float) or not 0<=v<=250000 or int(v)!=v:raise ValueError('JOURNAL_COUNT_INVALID')
                c.append(int(v))
            elif isinstance(v,str) and not v.startswith('=') and len(v)<=4096:c.append(v)
            else:raise ValueError('UNSUPPORTED_CELL')
        out.append(c+[None]*(len(HEADERS[tab])-len(c)))
    return out


def _time(s):
    if not isinstance(s,str) or len(s)>40:raise ValueError('INVALID_TIME')
    t=datetime.fromisoformat(s)
    if t.utcoffset() is None:raise ValueError('UTC_OFFSET_REQUIRED')
    return t


def _snapshot(tab,s):
    if s.get('snapshot_complete') is not True or tuple(s.get('header',()))!=HEADERS[tab] or type(s.get('sheet_id')) is not int or s['sheet_id']<0 or type(s.get('grid_rows')) is not int or not 1<=s['grid_rows']<=10000 or len(s.get('existing_rows',()))+1!=s['grid_rows']:raise ValueError('SNAPSHOT_INCOMPLETE')
    return canonical(tab,s['existing_rows'])


def _expected(tab,old,rows):
    last=max((i+1 for i,r in enumerate(old) if any(v is not None for v in r)),default=0)
    if last+len(rows)>len(old):raise ValueError('GRID_CAPACITY')
    result=old[:];result[last:last+len(rows)]=canonical(tab,rows);return result


def _request(tab,s,rows):
    def cell(i,v):
        if v is None or v=='':return {}
        if tab==TABLE and i==AMOUNT_IDX or tab==JOURNAL and i in COUNTS:
            if type(v) not in (int,float):raise ValueError('NUMBER_REQUIRED')
            return {'userEnteredValue':{'numberValue':v}}
        return {'userEnteredValue':{'stringValue':v}}
    return {'appendCells':{'sheetId':s['sheet_id'],'rows':[{'values':[cell(i,v) for i,v in enumerate(row)]} for row in rows],'fields':'userEnteredValue'}}


def build_batch(plan, snapshots, *, batch_id, approval_id, started, finished):
    """No I/O. Return exact requests and expected full readback for three tabs.

    Call only after all inputs and approval are bound to a single live version.
    Counts are attributed to the actual source observation selected for ADD;
    other identical observations are MATCH, not separate inserted rows.
    """
    if plan.get('status')!='CASH_BALANCE_PROPOSAL_ONLY' or plan.get('write_authorized') is not False or plan.get('import_ready') is not False:raise ValueError('PLAN_BLOCKED')
    if any(not isinstance(v,str) or not re.fullmatch('[0-9a-f]{32}',v) for v in (batch_id,approval_id)):raise ValueError('APPROVAL_ID_INVALID')
    start,end=_time(started),_time(finished)
    if end<start:raise ValueError('TIME_ORDER')
    day=_day(end.date().isoformat());old={tab:_snapshot(tab,snapshots[tab]) for tab in HEADERS}
    version=plan.get('snapshot_version');modified=snapshots[TABLE].get('snapshot_modified')
    if not isinstance(version,str) or not version.isdigit() or not modified or any(snapshots[t].get('snapshot_version')!=version or snapshots[t].get('snapshot_modified')!=modified for t in HEADERS) or len({snapshots[t]['sheet_id'] for t in HEADERS})!=3:raise ValueError('SNAPSHOT_BINDING')
    if plan.get('cash_snapshot_digest')!=snapshots[TABLE].get('snapshot_digest'):raise ValueError('CASH_BINDING')
    if not DIGEST.fullmatch(plan.get('registry_digest','')):raise ValueError('REGISTRY_BINDING')
    rows={t:[] for t in HEADERS}; additions={};refs=set(); audit=plan['audit'];by_doc=defaultdict(Counter)
    if len(audit)>1000 or len(plan['proposals'])>500:raise ValueError('BATCH_LIMIT')
    for item in audit:
        if set(item)!={'key','sha256','locator','action','reason'} or not KEY.fullmatch(item['key']) or not DIGEST.fullmatch(item['sha256']) or not re.fullmatch(r'cash:row=[1-9][0-9]*:(?:outgoing_total|planned_total)',item['locator']) or item['action'] not in ('ADD','MATCH','REVIEW','CONFLICT') or not re.fullmatch('[A-Z_]{1,80}',item['reason']):raise ValueError('AUDIT_ITEM_INVALID')
        ref=(item['sha256'],item['locator'])
        if ref in refs:raise ValueError('DUPLICATE_SOURCE')
        refs.add(ref);by_doc[item['sha256']][item['action']]+=1
        if item['action']=='ADD':
            if item['key'] in additions:raise ValueError('DUPLICATE_ADD')
            additions[item['key']]=ref
        if item['action'] in ('REVIEW','CONFLICT'):
            issue=payload_hash({'table':TABLE,'source':ref,'reason':item['reason'],'key':item['key']})
            rows[CONTROL].append([issue,batch_id,TABLE,item['key'],*ref,item['reason'],'','','','ОТКРЫТО',day,'',''])
    if Counter(x['action'] for x in audit if x['action'] in ('ADD','MATCH','CONFLICT')) != Counter({k:v for k,v in plan['decisions'].items() if k in ('ADD','MATCH','CONFLICT')}):raise ValueError('AUDIT_COUNTS_MISMATCH')
    if len(rows[CONTROL])!=len(plan['review']):raise ValueError('REVIEW_COUNTS_MISMATCH')
    for p in plan['proposals']:
        c=p['cells'].copy();key=c['Ключ записи']
        if tuple(c)!=HEADER or additions.pop(key,None)!=(c['SHA-256 отчёта'],c['Источник в отчёте']) or not _numeric_safe(c['Сумма']):raise ValueError('PROPOSAL_MISMATCH')
        c['Дата импорта']=day;c['Статус проверки']='REPORTED_DATE_ONLY_VERIFIED';c['Сумма']=float(c['Сумма'])
        rows[TABLE].append(list(c.values()))
    if additions:raise ValueError('MISSING_ADDITIONS')
    # Never silently reuse an existing issue ID or resolve it by overwriting.
    # Same ID with different source details is a corruption; stop.
    existing={}
    for r in old[CONTROL]:
        if not any(v is not None for v in r):continue
        if not isinstance(r[0],str) or r[0] in existing:raise ValueError('CONTROL_KEY_INVALID')
        existing[r[0]]=r
    new=[]
    for r in rows[CONTROL]:
        if r[0] in existing:
            if existing[r[0]][2:7]!=r[2:7] or existing[r[0]][10]!='ОТКРЫТО':raise ValueError('CONTROL_KEY_CONFLICT')
            continue
        new.append(r)
    rows[CONTROL]=new
    if not rows[TABLE] and not rows[CONTROL]:return {'status':'NO_CHANGES','requests':[],'expected':old,'rows':rows}
    for r in old[JOURNAL]:
        if r[0]==batch_id:raise ValueError('JOURNAL_APPROVAL_ALREADY_RECORDED')
    for sha,c in sorted(by_doc.items()):
        rows[JOURNAL].append([batch_id,sha,started,finished,VERSION,SCHEMA,TABLE,sum(c.values()),c['ADD'],c['MATCH'],0,c['CONFLICT'],0,f"ЧАСТИЧНО: ОСТАТКИ ДЕНЕГ; НА ПРОВЕРКЕ={c['REVIEW']+c['CONFLICT']}",approval_id,'ПОДЛЕЖИТ СВЕРКЕ'])
    expected={t:_expected(t,old[t],rows[t]) for t in HEADERS}
    return {'status':'BATCH_PREPARED_ONLY','requests':[_request(t,snapshots[t],rows[t]) for t in HEADERS if rows[t]],'expected':expected,'rows':rows}
