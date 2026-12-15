"""Local immutable cache of public CBR archives, not approved class evidence.

The caller supplies a dedicated SQLite connection; no paths or remote requests
can be supplied by an MCP caller. A publication may be revised, so preserve
every distinct artifact and never silently choose one of conflicting versions.
"""
from datetime import date
from hashlib import sha256
import re
import sqlite3

from . import cbr_reference_archive as cbr

VERSION=1
MAX_CACHE_BYTES=512*1024*1024
MAX_ARCHIVES=100


def _idle(db):
    if not isinstance(db,sqlite3.Connection) or db.in_transaction:
        raise ValueError('DEDICATED_IDLE_CBR_CACHE_REQUIRED')


def _tables(db):
    return {r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view','trigger') "
        "AND name NOT LIKE 'sqlite_%'")}


def initialize_cache(db):
    _idle(db)
    db.execute('BEGIN IMMEDIATE')
    try:
        version=db.execute('PRAGMA user_version').fetchone()[0]
        tables=_tables(db)
        if version==VERSION and tables=={'cbr_publications'}:
            db.commit()
            return
        if version!=0 or tables:
            raise ValueError('CBR_CACHE_SCHEMA')
        db.execute("""CREATE TABLE cbr_publications(
            publication_date TEXT NOT NULL, artifact_sha256 TEXT NOT NULL,
            source_url TEXT NOT NULL, archive BLOB NOT NULL,
            PRIMARY KEY(publication_date,artifact_sha256))""")
        db.execute('PRAGMA user_version=1')
        db.commit()
    except BaseException:
        db.rollback()
        raise


def _ready(db):
    _idle(db)
    if db.execute('PRAGMA user_version').fetchone()[0]!=VERSION or _tables(db)!={'cbr_publications'}:
        raise ValueError('CBR_CACHE_NOT_INITIALIZED')


def _publication(publication,today):
    if type(today) is not date or not isinstance(publication,dict) or set(publication)!={'publication_date','url'}:
        raise ValueError('CBR_PUBLICATION_INPUT')
    day=cbr._archive_date(publication['url'])
    if day!=publication['publication_date'] or day>today.isoformat():
        raise ValueError('CBR_PUBLICATION_DATE')
    url='https://www.cbr.ru'+publication['url'].split('.ru',1)[1]
    return day,url


def store_publication(db,publication,data,*,today):
    _ready(db)
    day,url=_publication(publication,today)
    result=cbr.parse_publication(data,url=url)
    digest=sha256(data).hexdigest()
    if result.get('artifact_sha256')!=digest or result.get('publication_date')!=day:
        raise ValueError('CBR_ARTIFACT_BINDING')
    db.execute('BEGIN IMMEDIATE')
    try:
        previous=db.execute('SELECT source_url,archive FROM cbr_publications WHERE publication_date=? AND artifact_sha256=?',(day,digest)).fetchone()
        count,total=db.execute('SELECT COUNT(*),COALESCE(SUM(length(archive)),0) FROM cbr_publications').fetchone()
        if previous is not None:
            if previous[0]!=url or previous[1]!=data:
                raise ValueError('CBR_CACHE_INTEGRITY')
            stored=False
        else:
            if count>=MAX_ARCHIVES or total+len(data)>MAX_CACHE_BYTES:
                raise ValueError('CBR_CACHE_LIMIT')
            db.execute('INSERT INTO cbr_publications VALUES(?,?,?,?)',(day,digest,url,data))
            stored=True
        versions=db.execute('SELECT COUNT(*) FROM cbr_publications WHERE publication_date=?',(day,)).fetchone()[0]
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return {'status':'CBR_PUBLICATION_VERSION_CONFLICT' if versions!=1 else 'CBR_PUBLICATION_CACHED',
            'publication_date':day,'artifact_sha256':digest,'stored':stored,
            'versions':versions,'write_authorized':False}


def store_verified_local_publication(db,publication,data,*,today,expected_sha256):
    """Reuse previously acquired public archives with a trusted local digest.

    Internal-only entry point: caller reads a bounded file from the dedicated
    project cache and supplies the digest recorded at acquisition. A filename
    or digest computed from the current unverified bytes is not provenance.
    Original files are unchanged; the normal parser and revision checks apply.
    """
    if (not isinstance(expected_sha256,str)
            or not re.fullmatch(r'[0-9a-f]{64}',expected_sha256)
            or not isinstance(data,bytes)
            or not 0<len(data)<=cbr.MAX_ARCHIVE_BYTES
            or sha256(data).hexdigest()!=expected_sha256):
        raise ValueError('CBR_LOCAL_ARTIFACT_UNVERIFIED')
    return store_publication(db,publication,data,today=today)


def load_publication(db,publication,*,today):
    _ready(db)
    day,url=_publication(publication,today)
    rows=db.execute('SELECT artifact_sha256,source_url,length(archive) FROM cbr_publications WHERE publication_date=? LIMIT 2',(day,)).fetchall()
    if not rows:
        return {'status':'CBR_CACHE_MISS','publication_date':day}
    if len(rows)!=1:
        return {'status':'CBR_PUBLICATION_VERSION_CONFLICT','publication_date':day}
    digest,stored_url,size=rows[0]
    if stored_url!=url or not isinstance(digest,str) or not 0<size<=cbr.MAX_ARCHIVE_BYTES:
        raise ValueError('CBR_CACHE_INTEGRITY')
    data=db.execute('SELECT archive FROM cbr_publications WHERE publication_date=? AND artifact_sha256=?',(day,digest)).fetchone()
    if not data or not isinstance(data[0],bytes) or len(data[0])!=size or sha256(data[0]).hexdigest()!=digest:
        raise ValueError('CBR_CACHE_INTEGRITY')
    result=cbr.parse_publication(data[0],url=url)
    if result.get('artifact_sha256')!=digest or result.get('publication_date')!=day:
        raise ValueError('CBR_ARTIFACT_BINDING')
    # Catch a concurrent revision inserted while parsing.
    if db.execute('SELECT COUNT(*) FROM cbr_publications WHERE publication_date=?',(day,)).fetchone()[0]!=1:
        return {'status':'CBR_PUBLICATION_VERSION_CONFLICT','publication_date':day}
    return result


def get_or_fetch_publication(db,publication,*,today):
    """Reuse an intact cached version; a conflict or corruption never triggers retry."""
    result=load_publication(db,publication,today=today)
    if result['status']!='CBR_CACHE_MISS':
        return result
    _,url=_publication(publication,today)
    data=cbr._fetch(url,cbr.MAX_ARCHIVE_BYTES)
    stored=store_publication(db,publication,data,today=today)
    if stored['status']!='CBR_PUBLICATION_CACHED':
        return stored
    return load_publication(db,publication,today=today)


def cache_status(db):
    _ready(db)
    count,size,days=db.execute('SELECT COUNT(*),COALESCE(SUM(length(archive)),0),COUNT(DISTINCT publication_date) FROM cbr_publications').fetchone()
    return {'status':'CBR_CACHE_STATUS','archives':count,'archive_bytes':size,
            'publication_days':days,'extra_versions':count-days,
            'max_archive_bytes':MAX_CACHE_BYTES}
