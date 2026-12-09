"""Private technical journal of register append attempts; no raw document data."""
from contextlib import closing
from datetime import datetime, timezone
import re
import sqlite3

from .record_reconciliation import payload_hash

TERMINAL = {'REPORT_REGISTER_BLOCKED', 'REPORT_REGISTER_APPEND_VERIFIED',
            'REPORT_REGISTER_READBACK_REVIEW', 'REPORT_REGISTER_OUTCOME_UNKNOWN'}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _connect(path):
    c = sqlite3.connect(path, timeout=10)
    try:
        c.execute('CREATE TABLE IF NOT EXISTS events (plan_id TEXT NOT NULL, phase TEXT NOT NULL, at_utc TEXT NOT NULL, intent_hash TEXT NOT NULL, status TEXT NOT NULL, candidate_count INTEGER NOT NULL, written INTEGER, PRIMARY KEY(plan_id,phase))')
        c.commit()
        return c
    except BaseException:
        c.close()
        raise


def run_logged(path, plan_id, intent, operation):
    if not isinstance(plan_id, str) or not re.fullmatch('[a-f0-9]{32}', plan_id):
        raise ValueError('INVALID_PLAN_ID')
    digest, count = payload_hash(intent), len(intent['rows'])
    try:
        with closing(_connect(path)) as c, c:
            c.execute('BEGIN IMMEDIATE')
            # Do not start a later write while an earlier outcome is unknown.
            unresolved = c.execute(
                """SELECT 1 FROM events s LEFT JOIN events e
                   ON e.plan_id=s.plan_id AND e.phase='END'
                   WHERE s.phase='START' AND (e.status IS NULL OR e.status IN
                   ('REPORT_REGISTER_OUTCOME_UNKNOWN','REPORT_REGISTER_READBACK_REVIEW'))
                   AND NOT EXISTS (SELECT 1 FROM events r WHERE r.plan_id=s.plan_id
                       AND r.phase='RECOVERY' AND r.status='REPORT_REGISTER_RECOVERY_VERIFIED'
                       AND r.intent_hash=s.intent_hash AND r.candidate_count=s.candidate_count
                       AND r.written=s.candidate_count
                       AND e.status IN ('REPORT_REGISTER_OUTCOME_UNKNOWN','REPORT_REGISTER_READBACK_REVIEW'))
                   LIMIT 1"""
            ).fetchone()
            if unresolved:
                return {'status':'REPORT_REGISTER_BLOCKED','reason':'PRIOR_OUTCOME_REQUIRES_RECONCILIATION',
                        'written':0,'retry_allowed':False,'import_ready':False}
            c.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?)',
                      (plan_id,'START',_now(),digest,'STARTED',count,None))
    except (sqlite3.Error, OSError):
        return {'status':'REPORT_REGISTER_BLOCKED','reason':'AUDIT_START_FAILED_OR_ALREADY_STARTED',
                'written':0,'retry_allowed':False,'import_ready':False}
    try:
        result = operation()
        if not isinstance(result, dict) or result.get('status') not in TERMINAL:
            raise ValueError('INVALID_OUTCOME')
    except Exception:
        result = {'status':'REPORT_REGISTER_OUTCOME_UNKNOWN','written':None,
                  'retry_allowed':False,'import_ready':False}
    try:
        with closing(_connect(path)) as c, c:
            c.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?)',
                      (plan_id,'END',_now(),digest,result['status'],count,result.get('written')))
    except (sqlite3.Error, OSError):
        return {'status':'REPORT_REGISTER_OUTCOME_UNKNOWN','reason':'AUDIT_FINALIZATION_FAILED',
                'written':None,'retry_allowed':False,'import_ready':False}
    return result
