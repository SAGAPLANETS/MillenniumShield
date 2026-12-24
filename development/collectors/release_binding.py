"""External, non-self-referencing release manifest binding & Ed25519 trusted anchor (Stage 3 D1 + Stage 4 Section 7)."""

from hashlib import sha256, sha512
import json
from pathlib import Path
import subprocess


SCHEMA_V1 = 'MILLENNIUMSHIELD_RELEASE_MANIFEST_V1'
SCHEMA_V2 = 'MILLENNIUMSHIELD_RELEASE_MANIFEST_V2'
SCHEMA = SCHEMA_V2
BASE_COMMIT_SHA = '4a2d7ff2421cd62e89418a2922b02be86092cb5f'
EXPECTED_SAFETY = {
    'PIT_VALID': 0,
    'STEP05_REAL_FORECAST': 'ABSTAIN',
    'STEP06_REAL_ROUTE': 'WAIT',
    'FORMAL_TRADE_PERMISSION': 'DENY',
    'AUTO_TRADE': 'PROHIBITED',
}

# Stage 4 + P0 FCR-authorized modifications within the historical 79 files (never altering original 3 worktrees).
STAGE4_FCR_AUTHORIZED_DELTAS = {
    'development/bus/schema.py': 'FCR-2+P0-BOUNDED-FAST-SKEW',
    'development/collectors/crypto_collector.py': 'FCR-2+STAGE4-SEC-NET-HARDENING+P0-BOUNDED-FAST-SKEW',
    'development/collectors/crypto_warmup.py': 'STAGE4-SEC-NET-HARDENING',
    'development/collectors/macro_collector.py': 'STAGE4-SEC-NET-HARDENING',
    'development/regime/step04_adapter.py': 'FCR-2+P0-OPTIONAL-MACRO-ADVISORY',
    'development/step10/ws_connector.py': 'STAGE4-SEC-NET-HARDENING',
    'development/step10/ws_smoke.py': 'STAGE4-SEC-NET-HARDENING',
    'development/bus/test_bus.py': 'FCR-3',
    'development/collectors/test_crypto_collector.py': 'FCR-3',
    'development/collectors/test_macro_collector.py': 'FCR-3',
    'development/collectors/test_step03_causal.py': 'FCR-3',
    'development/collectors/test_step03_decimal.py': 'FCR-3',
    'development/collectors/test_step03_remediation.py': 'FCR-3',
    'development/forecast/test_step05_offline.py': 'FCR-3',
    'development/regime/test_step04_regime.py': 'FCR-3',
}

DEFAULT_KEY_ID = 'stage4-offline-candidate-20261205'
TRUSTED_RELEASE_PUBKEYS: dict[str, str] = {
    DEFAULT_KEY_ID: '22e07b705099d77974e7db5b7519962bd4bd4e84ab9c106138dd397ec3a2f071',
}

# --- Pure-stdlib RFC 8032 Ed25519 implementation ---
_Q = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _Q - 2, _Q)) % _Q
_I = pow(2, (_Q - 1) // 4, _Q)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(_D * y * y + 1, _Q - 2, _Q) % _Q
    x = pow(xx, (_Q + 3) // 8, _Q)
    if (x * x - xx) % _Q != 0:
        x = (x * _I) % _Q
    if x % 2 != 0:
        x = _Q - x
    return x


_BY = (4 * pow(5, _Q - 2, _Q)) % _Q
_BX = _xrecover(_BY)
_B = (_BX, _BY, 1, (_BX * _BY) % _Q)
_NEUTRAL = (0, 1, 1, 0)


def _ed_add(p: tuple[int, int, int, int], q: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    x1, y1, z1, t1 = p
    x2, y2, z2, t2 = q
    a = ((y1 - x1) * (y2 - x2)) % _Q
    b = ((y1 + x1) * (y2 + x2)) % _Q
    c = (2 * _D * t1 * t2) % _Q
    d = (2 * z1 * z2) % _Q
    e = (b - a) % _Q
    f = (d - c) % _Q
    g = (d + c) % _Q
    h = (b + a) % _Q
    return ((e * f) % _Q, (g * h) % _Q, (f * g) % _Q, (e * h) % _Q)


def _ed_mul(p: tuple[int, int, int, int], e: int) -> tuple[int, int, int, int]:
    res = _NEUTRAL
    cur = p
    k = e
    while k > 0:
        if k & 1:
            res = _ed_add(res, cur)
        cur = _ed_add(cur, cur)
        k >>= 1
    return res


def _encode_point(p: tuple[int, int, int, int]) -> bytes:
    x, y, z, _ = p
    zi = pow(z, _Q - 2, _Q)
    xp = (x * zi) % _Q
    yp = (y * zi) % _Q
    bits = yp | ((xp & 1) << 255)
    return bits.to_bytes(32, 'little')


def _decode_point(raw: bytes) -> tuple[int, int, int, int] | None:
    if len(raw) != 32:
        return None
    bits = int.from_bytes(raw, 'little')
    y = bits & ((1 << 255) - 1)
    if y >= _Q:
        return None
    sign = bits >> 255
    u = (y * y - 1) % _Q
    v = (_D * y * y + 1) % _Q
    if v == 0:
        return None
    # Tonelli/RFC8032 sqrt(u/v) mod q
    uv3 = (u * pow(v, 3, _Q)) % _Q
    uv7 = (u * pow(v, 7, _Q)) % _Q
    x = (uv3 * pow(uv7, (_Q - 5) // 8, _Q)) % _Q
    vx2 = (v * x * x) % _Q
    if vx2 == u:
        pass
    elif vx2 == (-u) % _Q:
        x = (x * _I) % _Q
    else:
        return None
    if x == 0 and sign == 1:
        return None
    if (x & 1) != sign:
        x = _Q - x
    return (x, y, 1, (x * y) % _Q)


def _clamp_scalar(seed: bytes) -> tuple[int, bytes]:
    if len(seed) != 32:
        raise ValueError('ED25519_SEED_32_BYTES_REQUIRED')
    h = sha512(seed).digest()
    a = int.from_bytes(h[:32], 'little')
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def ed25519_public_key(seed: bytes) -> bytes:
    a, _ = _clamp_scalar(seed)
    return _encode_point(_ed_mul(_B, a))


def ed25519_sign(seed: bytes, msg: bytes) -> bytes:
    a, prefix = _clamp_scalar(seed)
    pk = _encode_point(_ed_mul(_B, a))
    r = int.from_bytes(sha512(prefix + msg).digest(), 'little') % _L
    r_enc = _encode_point(_ed_mul(_B, r))
    k = int.from_bytes(sha512(r_enc + pk + msg).digest(), 'little') % _L
    s = (r + k * a) % _L
    return r_enc + s.to_bytes(32, 'little')


def ed25519_verify(public_key: bytes, msg: bytes, signature: bytes) -> bool:
    if len(public_key) != 32 or len(signature) != 64:
        return False
    a_pt = _decode_point(public_key)
    r_pt = _decode_point(signature[:32])
    s = int.from_bytes(signature[32:], 'little')
    if a_pt is None or r_pt is None or s >= _L:
        return False
    k = int.from_bytes(sha512(signature[:32] + public_key + msg).digest(), 'little') % _L
    lhs = _ed_mul(_B, s)
    rhs = _ed_add(r_pt, _ed_mul(a_pt, k))
    return _encode_point(lhs) == _encode_point(rhs)


def _digest_bytes(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def _digest_file(path: Path) -> str:
    return _digest_bytes(path.read_bytes())


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def _safe_rel_path(repo: Path, rel: str) -> Path:
    _require(isinstance(rel, str) and bool(rel) and not Path(rel).is_absolute(), 'RELEASE_INVALID_REL_PATH')
    candidate = (repo / rel).resolve()
    _require(candidate.is_relative_to(repo.resolve()), 'RELEASE_PATH_OUTSIDE_REPO')
    _require(
        not any(
            p.is_symlink() or p.is_junction()
            for p in (repo / rel, *(repo / rel).parents)
            if p != repo and p.is_relative_to(repo)
        ),
        'RELEASE_PATH_ALIAS',
    )
    return candidate


def _hash_map(repo: Path, rel_paths: list[str] | tuple[str, ...]) -> dict[str, str]:
    out = {}
    for rel in sorted(set(rel_paths)):
        norm = Path(rel).as_posix()
        path = _safe_rel_path(repo, norm)
        _require(path.is_file(), f'RELEASE_MISSING_FILE:{norm}')
        out[norm] = _digest_file(path)
    return out


def build_manifest(
    repo: Path,
    *,
    release_id: str,
    commit_sha: str,
    frozen_pins_path: Path,
    runtime_paths: list[str] | tuple[str, ...],
    research_paths: list[str] | tuple[str, ...],
    isolated_paths: list[str] | tuple[str, ...] = (),
    binary_path: Path | None = None,
    fcr_authorized_deltas: dict[str, str] | None = None,
) -> dict:
    """Build an external release manifest binding git HEAD, files, frozen/FCR pins, and native binary."""
    repo = repo.resolve()
    pins_raw = json.loads(frozen_pins_path.read_bytes())
    frozen_entries = pins_raw['frozen']
    _require(len(frozen_entries) == 79, 'RELEASE_FROZEN_COUNT_MISMATCH')
    fcr_map = dict(fcr_authorized_deltas or {})
    frozen_unchanged = {}
    fcr_deltas = {}
    for item in frozen_entries:
        rel = Path(item['path']).as_posix()
        path = _safe_rel_path(repo, rel)
        actual = _digest_file(path)
        if rel in fcr_map:
            fcr_deltas[rel] = {
                'fcr_id': fcr_map[rel],
                'historical_sha256': item['sha256'],
                'candidate_sha256': actual,
            }
        else:
            _require(actual == item['sha256'], f'RELEASE_FROZEN_HASH_MISMATCH:{rel}')
            frozen_unchanged[rel] = actual

    runtime_map = _hash_map(repo, runtime_paths)
    research_map = _hash_map(repo, research_paths)
    isolated_map = _hash_map(repo, isolated_paths)

    native_info = None
    if binary_path is not None:
        bin_resolved = binary_path.resolve()
        _require(bin_resolved.is_file(), 'RELEASE_BINARY_MISSING')
        native_info = {
            'path': str(bin_resolved),
            'name': bin_resolved.name,
            'sha256': _digest_file(bin_resolved),
            'bytes': bin_resolved.stat().st_size,
        }

    manifest = {
        'schema': SCHEMA_V2 if fcr_map else SCHEMA_V1,
        'release_id': release_id,
        'base_commit_sha': BASE_COMMIT_SHA,
        'commit_sha': commit_sha,
        'frozen_pins_sha256': _digest_file(frozen_pins_path),
        'frozen_core_count': len(frozen_entries),
        'runtime_chain': runtime_map,
        'research_chain': research_map,
        'isolated_experiments': isolated_map,
        'native_binary': native_info,
        'safety_gates': dict(EXPECTED_SAFETY),
    }
    if fcr_map:
        manifest['frozen_core_unchanged'] = frozen_unchanged
        manifest['fcr_authorized_deltas'] = fcr_deltas
    else:
        manifest['frozen_core'] = frozen_unchanged
    return manifest


def sign_manifest_bytes(
    manifest_bytes: bytes,
    seed_hex: str,
    *,
    key_id: str = DEFAULT_KEY_ID,
) -> dict:
    seed = bytes.fromhex(seed_hex)
    sig = ed25519_sign(seed, manifest_bytes)
    return {
        'schema': 'MILLENNIUMSHIELD_RELEASE_SIGNATURE_V1',
        'algorithm': 'Ed25519',
        'key_id': key_id,
        'manifest_sha256': _digest_bytes(manifest_bytes),
        'signature_hex': sig.hex(),
    }


def sign_manifest_file(
    manifest_path: Path,
    seed_hex: str,
    *,
    key_id: str = DEFAULT_KEY_ID,
    signature_path: Path | None = None,
) -> Path:
    manifest_resolved = manifest_path.resolve()
    _require(not (manifest_resolved.is_symlink() or manifest_resolved.is_junction()), 'RELEASE_MANIFEST_ALIAS')
    _require(manifest_resolved.is_file(), 'RELEASE_MANIFEST_MISSING')
    raw = manifest_resolved.read_bytes()
    sig_doc = sign_manifest_bytes(raw, seed_hex, key_id=key_id)
    out = signature_path if signature_path is not None else Path(str(manifest_resolved) + '.sig.json')
    out.write_text(json.dumps(sig_doc, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return out


def verify_manifest(
    repo: Path,
    manifest_path: Path,
    expected_manifest_sha256: str,
    *,
    frozen_pins_path: Path | None = None,
    expected_release_id: str | None = None,
    expected_commit_sha: str | None = None,
    check_git_head: bool = True,
    check_research: bool = False,
    check_binary: bool = False,
    signature_path: Path | None = None,
    require_signature: bool = False,
    trusted_pubkeys: dict[str, str] | None = None,
) -> dict:
    """Atomically read and verify an external release manifest against disk, frozen/FCR pins, git HEAD, and Ed25519 anchor."""
    repo = repo.resolve()
    manifest_resolved = manifest_path.resolve()
    _require(not (manifest_resolved.is_symlink() or manifest_resolved.is_junction()), 'RELEASE_MANIFEST_ALIAS')
    _require(manifest_resolved.is_file(), 'RELEASE_MANIFEST_MISSING')

    raw = manifest_resolved.read_bytes()
    actual_manifest_sha = _digest_bytes(raw)
    _require(actual_manifest_sha == expected_manifest_sha256, 'RELEASE_MANIFEST_SHA256_MISMATCH')

    if require_signature or signature_path is not None:
        sig_file = signature_path if signature_path is not None else Path(str(manifest_resolved) + '.sig.json')
        _require(not (sig_file.is_symlink() or sig_file.is_junction()), 'RELEASE_SIGNATURE_ALIAS')
        _require(sig_file.is_file(), 'RELEASE_SIGNATURE_MISSING')
        sig_doc = json.loads(sig_file.read_bytes())
        _require(
            isinstance(sig_doc, dict)
            and sig_doc.get('schema') == 'MILLENNIUMSHIELD_RELEASE_SIGNATURE_V1'
            and sig_doc.get('algorithm') == 'Ed25519',
            'RELEASE_SIGNATURE_FORMAT_INVALID',
        )
        key_id = sig_doc.get('key_id')
        keys = TRUSTED_RELEASE_PUBKEYS if trusted_pubkeys is None else trusted_pubkeys
        _require(isinstance(key_id, str) and key_id in keys, f'RELEASE_SIGNER_UNTRUSTED:{key_id}')
        _require(sig_doc.get('manifest_sha256') == actual_manifest_sha, 'RELEASE_SIGNATURE_HASH_MISMATCH')
        pub_bytes = bytes.fromhex(keys[key_id])
        try:
            sig_bytes = bytes.fromhex(str(sig_doc.get('signature_hex', '')))
        except ValueError as exc:
            raise ValueError('RELEASE_SIGNATURE_INVALID') from exc
        _require(ed25519_verify(pub_bytes, raw, sig_bytes), 'RELEASE_SIGNATURE_INVALID')

    manifest = json.loads(raw)
    schema = manifest.get('schema') if isinstance(manifest, dict) else None
    _require(schema in (SCHEMA_V1, SCHEMA_V2), 'RELEASE_MANIFEST_SCHEMA_MISMATCH')
    _require(manifest.get('safety_gates') == EXPECTED_SAFETY, 'RELEASE_SAFETY_GATE_MISMATCH')
    _require(manifest.get('base_commit_sha') == BASE_COMMIT_SHA, 'RELEASE_BASE_COMMIT_MISMATCH')

    if expected_release_id is not None:
        _require(manifest.get('release_id') == expected_release_id, 'RELEASE_ID_MISMATCH')
    if expected_commit_sha is not None:
        _require(manifest.get('commit_sha') == expected_commit_sha, 'RELEASE_COMMIT_MISMATCH')

    if check_git_head:
        root_out, head_out = subprocess.check_output(
            [
                'git',
                '--no-optional-locks',
                '-c',
                f'safe.directory={repo.as_posix()}',
                '-C',
                str(repo),
                'rev-parse',
                '--show-toplevel',
                'HEAD',
            ],
            cwd=repo,
            text=True,
            timeout=5,
        ).splitlines()
        _require(Path(root_out).resolve() == repo, 'RELEASE_GIT_ROOT_MISMATCH')
        _require(head_out.strip() == manifest.get('commit_sha'), 'RELEASE_GIT_HEAD_MISMATCH')

    if schema == SCHEMA_V1:
        frozen_core = manifest.get('frozen_core')
        _require(isinstance(frozen_core, dict) and len(frozen_core) == 79, 'RELEASE_FROZEN_COUNT_MISMATCH')
        if frozen_pins_path is not None:
            _require(_digest_file(frozen_pins_path) == manifest.get('frozen_pins_sha256'), 'RELEASE_FROZEN_PINS_CHANGED')
            pins_raw = json.loads(frozen_pins_path.read_bytes())['frozen']
            _require(len(pins_raw) == 79, 'FREEZE_PINS_REQUIRED')
            for item in pins_raw:
                rel = Path(item['path']).as_posix()
                _require(frozen_core.get(rel) == item['sha256'], f'RELEASE_FROZEN_PIN_DRIFT:{rel}')
        for rel, expected_sha in frozen_core.items():
            path = _safe_rel_path(repo, rel)
            _require(path.is_file() and _digest_file(path) == expected_sha, f'RELEASE_FROZEN_FILE_CHANGED:{rel}')
    else:
        unchanged = manifest.get('frozen_core_unchanged')
        deltas = manifest.get('fcr_authorized_deltas')
        _require(isinstance(unchanged, dict) and isinstance(deltas, dict), 'RELEASE_V2_CORE_SECTIONS_REQUIRED')
        _require(not (set(unchanged) & set(deltas)), 'RELEASE_V2_OVERLAP_FORBIDDEN')
        _require(len(unchanged) + len(deltas) == 79, 'RELEASE_FROZEN_COUNT_MISMATCH')
        if frozen_pins_path is not None:
            _require(_digest_file(frozen_pins_path) == manifest.get('frozen_pins_sha256'), 'RELEASE_FROZEN_PINS_CHANGED')
            pins_raw = json.loads(frozen_pins_path.read_bytes())['frozen']
            _require(len(pins_raw) == 79, 'FREEZE_PINS_REQUIRED')
            for item in pins_raw:
                rel = Path(item['path']).as_posix()
                if rel in unchanged:
                    _require(unchanged[rel] == item['sha256'], f'RELEASE_FROZEN_PIN_DRIFT:{rel}')
                else:
                    _require(rel in deltas and deltas[rel].get('historical_sha256') == item['sha256'], f'RELEASE_FCR_HISTORICAL_DRIFT:{rel}')
        for rel, expected_sha in unchanged.items():
            path = _safe_rel_path(repo, rel)
            _require(path.is_file() and _digest_file(path) == expected_sha, f'RELEASE_FROZEN_FILE_CHANGED:{rel}')
        for rel, meta in deltas.items():
            _require(isinstance(meta, dict) and bool(meta.get('fcr_id')) and meta.get('candidate_sha256'), f'RELEASE_FCR_META_INVALID:{rel}')
            path = _safe_rel_path(repo, rel)
            _require(path.is_file() and _digest_file(path) == meta['candidate_sha256'], f'RELEASE_FCR_FILE_CHANGED:{rel}')

    runtime_chain = manifest.get('runtime_chain')
    _require(isinstance(runtime_chain, dict) and len(runtime_chain) > 0, 'RELEASE_RUNTIME_CHAIN_REQUIRED')
    for rel, expected_sha in runtime_chain.items():
        path = _safe_rel_path(repo, rel)
        _require(path.is_file() and _digest_file(path) == expected_sha, f'RELEASE_RUNTIME_FILE_CHANGED:{rel}')

    if check_research:
        research_chain = manifest.get('research_chain') or {}
        for rel, expected_sha in research_chain.items():
            path = _safe_rel_path(repo, rel)
            _require(path.is_file() and _digest_file(path) == expected_sha, f'RELEASE_RESEARCH_FILE_CHANGED:{rel}')

    if check_binary:
        native = manifest.get('native_binary')
        _require(isinstance(native, dict) and native.get('path') and native.get('sha256'), 'RELEASE_BINARY_MISSING')
        bin_path = Path(native['path']).resolve()
        _require(bin_path.is_file() and _digest_file(bin_path) == native['sha256'], 'RELEASE_BINARY_HASH_MISMATCH')

    return manifest
