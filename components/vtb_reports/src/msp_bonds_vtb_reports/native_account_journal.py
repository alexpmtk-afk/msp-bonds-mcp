"""Append-only local technical audit; no raw account IDs or values in journal.

The existing approval DB stores the exact approved intent including provenance.
A started attempt without a terminal result is unresolved; never auto-retry.
This local audit is not the final Google import journal.
"""
from contextlib import closing
from datetime import datetime, timezone
import re
import sqlite3
from .record_reconciliation import payload_hash

PLAN_ID=re.compile(r'[a-f0-9]{32}\Z')
TERMINAL={'NATIVE_ACCOUNT_APPEND_BLOCKED','NATIVE_ACCOUNT_APPEND_VERIFIED','NATIVE_ACCOUNT_READBACK_REVIEW','NATIVE_ACCOUNT_OUTCOME_UNKNOWN'}


def _now():return datetime.now(timezone.utc).isoformat()


def _connect(path):
    c=sqlite3.connect(path,timeout=10)
    try:
        c.execute('CREATE TABLE IF NOT EXISTS events (plan_id TEXT NOT NULL, phase TEXT NOT NULL, at_utc TEXT NOT NULL, intent_hash TEXT NOT NULL, status TEXT NOT NULL, candidate_count INTEGER NOT NULL, written INTEGER, PRIMARY KEY(plan_id,phase))')
        c.commit();return c
    except BaseException:
        c.close();raise


def run_logged(path,plan_id,intent,operation):
    if not isinstance(plan_id,str) or not PLAN_ID.fullmatch(plan_id):raise ValueError('INVALID_PLAN_ID')
    digest=payload_hash(intent);count=len(intent['rows'])
    try:
        with closing(_connect(path)) as c,c:
            c.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?)',(plan_id,'START',_now(),digest,'STARTED',count,None))
    except (sqlite3.Error,OSError):
        return {'status':'NATIVE_ACCOUNT_APPEND_BLOCKED','reason':'AUDIT_START_FAILED_OR_ALREADY_STARTED','written':0,'retry_allowed':False,'import_ready':False}
    try:
        result=operation()
        if not isinstance(result,dict) or result.get('status') not in TERMINAL:raise ValueError('UNKNOWN_OUTCOME')
    except Exception:
        result={'status':'NATIVE_ACCOUNT_OUTCOME_UNKNOWN','written':None,'retry_allowed':False,'import_ready':False}
    try:
        with closing(_connect(path)) as c,c:
            c.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?)',(plan_id,'END',_now(),digest,result['status'],count,result.get('written')))
    except (sqlite3.Error,OSError):
        return {'status':'NATIVE_ACCOUNT_OUTCOME_UNKNOWN','reason':'AUDIT_FINALIZATION_FAILED','written':None,'retry_allowed':False,'import_ready':False}
    return result
