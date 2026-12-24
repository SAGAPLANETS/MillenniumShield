"""Terminal publication and verification for REST capture databases."""
from contextlib import ExitStack, closing
from hashlib import file_digest, sha256
import json
import os
import sqlite3


MARKER_SCHEMA = 'MILLENNIUMSHIELD_CAPTURE_SEAL_V1'
MAIN_DB = 'step02.sqlite'
OPTIONAL_LEDGERS = ('shadow_forward_live.sqlite', 'step11_paper_journal_live.sqlite')
COMPLETE_CHECKPOINT = dict(busy=0, log_frames=0, checkpointed_frames=0)
TEMP_SEAL_FILES = ('result.json.tmp', 'SHA256SUMS.txt.tmp', 'SEALED.json.tmp')
MUTABLE_FILES = {'collector.log', 'supervisor.jsonl', 'stop.requested', 'SHA256SUMS.txt',
                 'SEALED.json', *TEMP_SEAL_FILES}

# Three independently audited pre-Wave-1 captures sealed before atomic SEALED.json marker was introduced,
# cryptographically pinned to their exact audited SHA256SUMS.txt SHA-256 digests (never name-only!).
LEGACY_PRE_MARKER_AUDITED_SHA256SUMS: dict[str, str] = {
    'd247935dd971430b9a9ba145ce035718': 'e11ca0f2f9fcaacb372bce02e5ab92f0ca8ac9f47c51dfddcf4f15747d6521ef',
    'b96c6f0f800d4025b69f09b0a9c150cc': 'af8351acd2505af458845534badccf095980961ea8ba3ebceb6ea35075e6edfc',
    '58f57f20e8ed4bdaa43bdf417aedb8e1': '54b07b6e3287b29cbc9e46e486a660e16024bd617e3bc61336d088239f027208',
}


def _hash(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def _nonempty_wal(cap, name):
    try:
        return (cap / (name + '-wal')).stat().st_size != 0
    except FileNotFoundError:
        return False


def _publish_text(cap, name, content):
    tmp = cap / (name + '.tmp')
    with tmp.open('x', encoding='utf-8', newline='\n') as out:
        out.write(content)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, cap / name)


def seal_capture(cap, result):
    """Publish the terminal marker while all covered databases are write-locked."""
    if (cap / 'SEALED.json').exists() or result.get('run_id') != cap.name:
        raise ValueError('CAPTURE_SEAL_ALREADY_PRESENT_OR_RUN_ID_MISMATCH')
    names = [MAIN_DB, *(name for name in OPTIONAL_LEDGERS if (cap / name).is_file())]
    with ExitStack() as locks:
        for name in names:
            path = cap / name
            db = locks.enter_context(closing(sqlite3.connect(path.resolve().as_uri() + '?mode=rw',
                                                            uri=True, timeout=5)))
            checkpoint = db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
            if checkpoint != (0, 0, 0):
                raise ValueError(f'LEDGER_WAL_CHECKPOINT_INCOMPLETE:{name}')
            db.execute('BEGIN IMMEDIATE')
            if _nonempty_wal(cap, name):
                raise ValueError(f'NONEMPTY_WAL_FORBIDDEN:{name}-wal')
            if name == MAIN_DB:
                if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                    raise ValueError('MAIN_MARKET_DB_INTEGRITY_FAILED')
                if db.execute('PRAGMA foreign_key_check').fetchone() is not None:
                    raise ValueError('MAIN_MARKET_DB_FOREIGN_KEYS_FAILED')

        result.update(wal_checkpoint=COMPLETE_CHECKPOINT.copy(), sqlite_integrity='ok',
                      sqlite_foreign_key_errors=[])
        _publish_text(cap, 'result.json', json.dumps(result, ensure_ascii=False, indent=2,
                                                     sort_keys=True, allow_nan=False) + '\n')
        sqlite_wals = {name + '-wal' for name in names}
        files = sorted(path for path in cap.rglob('*') if path.is_file()
                       and path.name not in MUTABLE_FILES and path.name not in sqlite_wals
                       and not path.name.endswith(('-shm', '.collector-lock')))
        _publish_text(cap, 'SHA256SUMS.txt', ''.join(
            f'{_hash(path)}  {path.relative_to(cap).as_posix()}\n' for path in files))
        marker = dict(schema=MARKER_SCHEMA, run_id=cap.name, file_count=len(files),
                      sha256sums_sha256=_hash(cap / 'SHA256SUMS.txt'),
                      result_json_sha256=_hash(cap / 'result.json'), sqlite_integrity='ok',
                      stop_reason=result.get('stop_reason'))
        _publish_text(cap, 'SEALED.json', json.dumps(marker, indent=2, sort_keys=True) + '\n')


def verify_capture_checksums(cap, *, require_seal_marker=False, require_checkpoint=False):
    """Return manifest presence, verification status and failure reason without opening SQLite."""
    try:
        return _verify(cap, require_seal_marker, require_checkpoint)
    except (OSError, ValueError):
        return True, False, 'SEALED_EVIDENCE_UNREADABLE'


def _verify(cap, require_seal_marker, require_checkpoint):
    for name in TEMP_SEAL_FILES:
        if (cap / name).exists():
            return True, False, f'INTERRUPTED_SEAL_TEMP_FILE:{name}'
    for name in (MAIN_DB, *OPTIONAL_LEDGERS):
        if _nonempty_wal(cap, name):
            return True, False, f'NONEMPTY_WAL_FORBIDDEN:{name}-wal'
    sums = cap / 'SHA256SUMS.txt'
    if not sums.is_file():
        return False, False, 'SHA256SUMS_MISSING'
    raw = sums.read_bytes()
    entries = {}
    for line in raw.decode('utf-8-sig').splitlines():
        if not line.strip():
            continue
        digest, _, name = line.partition('  ')
        if not name or name in entries:
            return True, False, 'SHA256SUMS_INVALID_ENTRY'
        entries[name] = digest.lower()

    optional = (name for name in OPTIONAL_LEDGERS if (cap / name).is_file() or name in entries)
    for name in ('result.json', MAIN_DB, *optional):
        if name not in entries:
            return True, False, f'SHA256SUMS_MISSING_ENTRY:{name}'
        if not (cap / name).is_file():
            return True, False, f'SEALED_FILE_MISSING:{name}'
        if _hash(cap / name) != entries[name]:
            return True, False, f'SHA256SUMS_MISMATCH:{name}'

    sums_sha = sha256(raw).hexdigest()
    marker_path = cap / 'SEALED.json'
    marker = None
    if marker_path.is_file():
        marker = json.loads(marker_path.read_bytes())
        if not isinstance(marker, dict) or marker.get('schema') != MARKER_SCHEMA:
            return True, False, 'SEALED_MARKER_CORRUPT'
        if marker.get('run_id') != cap.name:
            return True, False, 'SEALED_MARKER_RUN_ID_MISMATCH'
        if (marker.get('sha256sums_sha256') != sums_sha
                or marker.get('result_json_sha256') != entries['result.json']):
            return True, False, 'SEALED_MARKER_HASH_MISMATCH'
    elif require_seal_marker and LEGACY_PRE_MARKER_AUDITED_SHA256SUMS.get(cap.name) != sums_sha:
        return True, False, 'SEALED_MARKER_MISSING'

    if marker is not None or require_seal_marker or require_checkpoint:
        raw_result = (cap / 'result.json').read_bytes()
        if sha256(raw_result).hexdigest() != entries['result.json']:
            return True, False, 'SHA256SUMS_MISMATCH:result.json'
        result = json.loads(raw_result)
        if (not isinstance(result, dict) or not result.get('run_id')
                or ((marker is not None or require_seal_marker) and result['run_id'] != cap.name)):
            return True, False, 'SEALED_RESULT_RUN_ID_MISMATCH'
        checkpoint = result.get('wal_checkpoint')
        if (checkpoint != COMPLETE_CHECKPOINT
                or any(type(value) is not int for value in checkpoint.values())):
            return True, False, 'COMPLETED_WAL_CHECKPOINT_REQUIRED'
        if result.get('sqlite_integrity') != 'ok' or result.get('sqlite_foreign_key_errors') != []:
            return True, False, 'SEALED_RESULT_SQLITE_INTEGRITY_FAILED'
        if marker is not None and (marker.get('sqlite_integrity') != 'ok'
                                   or marker.get('stop_reason') != result.get('stop_reason')):
            return True, False, 'SEALED_MARKER_RESULT_MISMATCH'
    return True, True, None


def require_sealed_capture(cap, *, require_seal_marker):
    _, ok, reason = verify_capture_checksums(cap, require_seal_marker=require_seal_marker,
                                             require_checkpoint=True)
    if not ok:
        raise ValueError(reason)
