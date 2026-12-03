"""Read-only bounded preview of an explicitly configured verified VTB registry.

No cloud calls, financial writes, file creation or arbitrary path selectors.
The registry digest binds pages to one exact local snapshot. Every selected
file is independently checked against the registry before parsing.
"""
from hashlib import sha256
from pathlib import Path, PurePosixPath
from collections import Counter
import json
import re
from .structured_preview import preview_document, MAX_DOCUMENT_BYTES

FAMILY = {'Брокерский отчёт':'broker','Выписка по счёту депо':'depot',
          'Отчёт о выплатах по ценным бумагам':'payout'}
MAX_REGISTRY_BYTES=4*1024*1024
MAX_RECORDS=1000
MAX_BATCH=5
HEX=re.compile(r'[0-9a-f]{64}\Z')
REF=re.compile(r'V\d{4,5}\Z')


def _fail(reason):
    return {'status':'REGISTERED_PREVIEW_BLOCKED','reason':reason,'documents':[],
            'write_authorized':False,'import_ready':False}


def _read_bounded(path,limit):
    with path.open('rb') as f:
        data=f.read(limit+1)
    if len(data)>limit:raise ValueError('INPUT_LIMIT')
    return data


def _relative(value,category):
    if not isinstance(value,str) or not value or len(value)>1024 or any(ord(c)<32 for c in value) or ':' in value:
        raise ValueError('INVALID_REGISTRY_PATH')
    v=value.replace('\\','/'); parts=v.split('/')
    if len(parts)<3 or parts[0]!=category or any(not p or p in ('.','..') or p.endswith(('.', ' ')) for p in parts):
        raise ValueError('INVALID_REGISTRY_PATH')
    path=PurePosixPath(v)
    if path.suffix.casefold() not in ('.xlsx','.pdf'):
        raise ValueError('INVALID_REGISTRY_EXTENSION')
    return path


def _registry(raw):
    payload=json.loads(raw.decode('utf-8-sig'))
    rows=payload.get('records')
    if payload.get('status')!='OK' or payload.get('errors') or not isinstance(rows,list) or not 1<=len(rows)<=MAX_RECORDS or payload.get('total')!=len(rows):
        raise ValueError('REGISTRY_NOT_COMPLETE')
    paths=set();refs=set();out=[]
    for r in rows:
        if not isinstance(r,dict):raise ValueError('REGISTRY_ROW_INVALID')
        cat=r.get('archive_category');digest=r.get('sha256');size=r.get('size_bytes');ref=r.get('archive_ref')
        if cat not in FAMILY or not isinstance(digest,str) or not HEX.fullmatch(digest) or type(size) is not int or not 0<size<=MAX_DOCUMENT_BYTES or not isinstance(ref,str) or not REF.fullmatch(ref):
            raise ValueError('REGISTRY_ROW_INVALID')
        if r.get('drive_verification')!='MATCH' or not r.get('drive_file_id') or not r.get('drive_parent_folder_id'):
            raise ValueError('REGISTRY_REMOTE_UNVERIFIED')
        path=_relative(r.get('relative_path'),cat);key=path.as_posix().casefold()
        if key in paths or ref in refs:raise ValueError('REGISTRY_DUPLICATE_PATH_OR_REFERENCE')
        paths.add(key);refs.add(ref);out.append((r,path))
    return out


def _verified_file(root,path,row):
    # Never resolve an externally supplied path, or follow a symlink outside
    # the configured archive. Recheck the exact bytes that will be parsed.
    current=root
    for part in path.parts:
        current=current/part
        if current.is_symlink():raise ValueError('ARCHIVE_SYMLINK')
    resolved=current.resolve(strict=True)
    if not resolved.is_relative_to(root) or not resolved.is_file():raise ValueError('ARCHIVE_PATH_OUTSIDE_ROOT')
    data=_read_bounded(resolved,row['size_bytes'])
    if len(data)!=row['size_bytes'] or sha256(data).hexdigest()!=row['sha256']:
        raise ValueError('ARCHIVE_BYTES_MISMATCH')
    return data


def preview_registered_archive(root,registry_path,*,offset=0,limit=1,expected_registry_sha256=''):
    """Local-only runner; MCP wrapper supplies fixed project paths."""
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=MAX_BATCH:
        return _fail('INVALID_PAGE')
    if not isinstance(expected_registry_sha256,str) or (expected_registry_sha256 and not HEX.fullmatch(expected_registry_sha256)):
        return _fail('INVALID_REGISTRY_DIGEST')
    if offset and not expected_registry_sha256:return _fail('REGISTRY_DIGEST_REQUIRED_FOR_NEXT_PAGE')
    if root is None:return _fail('ARCHIVE_NOT_CONFIGURED')
    try:
        root=Path(root).resolve(strict=True)
        if not root.is_dir():return _fail('ARCHIVE_ROOT_UNAVAILABLE')
        raw=_read_bounded(Path(registry_path),MAX_REGISTRY_BYTES);digest=sha256(raw).hexdigest()
        if expected_registry_sha256 and digest!=expected_registry_sha256:return _fail('REGISTRY_CHANGED')
        rows=_registry(raw)
    except (OSError,ValueError,TypeError,AttributeError,KeyError):return _fail('REGISTRY_OR_ROOT_INVALID')
    if offset>=len(rows):return _fail('OFFSET_OUTSIDE_REGISTRY')
    reports=[]
    for row,path in rows[offset:offset+limit]:
        try:
            data=_verified_file(root,path,row)
            if row.get('classification_outcome')!='PASS' or row.get('classification_status')!='CLASSIFIED' or row.get('detected_category')!=row['archive_category']:
                raise ValueError('REGISTRY_CLASSIFICATION_REVIEW')
            result=preview_document(FAMILY[row['archive_category']],data)
        except (OSError,ValueError,TypeError,KeyError):
            result={'status':'PREVIEW_REVIEW_REQUIRED','issues':['REGISTRY_OR_ARCHIVE_FILE_UNVERIFIED'],'sections':{},'write_authorized':False,'import_ready':False}
        reports.append(dict(result,archive_ref=row['archive_ref']))
    try:
        if sha256(_read_bounded(Path(registry_path),MAX_REGISTRY_BYTES)).hexdigest()!=digest:return _fail('REGISTRY_CHANGED_DURING_READ')
    except (OSError,ValueError):return _fail('REGISTRY_CHANGED_DURING_READ')
    end=offset+len(reports)
    return {'status':'REGISTERED_PREVIEW_PAGE','registry_sha256':digest,'total_documents':len(rows),'offset':offset,'returned':len(reports),
            'next_offset':end if end<len(rows) else None,'documents':reports,'counts':dict(Counter(r['status'] for r in reports)),
            'write_authorized':False,'import_ready':False}


def preview_home_archive(offset=0,limit=1,expected_registry_sha256=''):
    """Resolve existing configured HOME paths without changing them."""
    from .archive import archive_root
    from msp_bonds_mcp.core.paths import runtime_dir
    return preview_registered_archive(archive_root(),runtime_dir()/'vtb_archive_registry.json',
                                      offset=offset,limit=limit,expected_registry_sha256=expected_registry_sha256)
