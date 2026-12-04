"""External, non-self-referencing release manifest binding (Stage 3 D1 fix)."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess


SCHEMA = 'MILLENNIUMSHIELD_RELEASE_MANIFEST_V1'
BASE_COMMIT_SHA = '4a2d7ff2421cd62e89418a2922b02be86092cb5f'
EXPECTED_SAFETY = {
    'PIT_VALID': 0,
    'STEP05_REAL_FORECAST': 'ABSTAIN',
    'STEP06_REAL_ROUTE': 'WAIT',
    'FORMAL_TRADE_PERMISSION': 'DENY',
    'AUTO_TRADE': 'PROHIBITED',
}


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
    _require(not any(p.is_symlink() or p.is_junction() for p in (repo / rel, *(repo / rel).parents)
                     if p != repo and p.is_relative_to(repo)), 'RELEASE_PATH_ALIAS')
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
) -> dict:
    """Build an external release manifest binding git HEAD, files, frozen pins, and native binary."""
    repo = repo.resolve()
    pins_raw = json.loads(frozen_pins_path.read_bytes())
    frozen_entries = pins_raw['frozen']
    _require(len(frozen_entries) == 79, 'RELEASE_FROZEN_COUNT_MISMATCH')
    frozen_core = {}
    for item in frozen_entries:
        rel = Path(item['path']).as_posix()
        path = _safe_rel_path(repo, rel)
        actual = _digest_file(path)
        _require(actual == item['sha256'], f'RELEASE_FROZEN_HASH_MISMATCH:{rel}')
        frozen_core[rel] = actual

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

    return {
        'schema': SCHEMA,
        'release_id': release_id,
        'base_commit_sha': BASE_COMMIT_SHA,
        'commit_sha': commit_sha,
        'frozen_pins_sha256': _digest_file(frozen_pins_path),
        'frozen_core_count': len(frozen_core),
        'frozen_core': frozen_core,
        'runtime_chain': runtime_map,
        'research_chain': research_map,
        'isolated_experiments': isolated_map,
        'native_binary': native_info,
        'safety_gates': dict(EXPECTED_SAFETY),
    }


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
) -> dict:
    """Atomically read and verify an external release manifest against disk, frozen pins, and git HEAD."""
    repo = repo.resolve()
    manifest_resolved = manifest_path.resolve()
    _require(not (manifest_resolved.is_symlink() or manifest_resolved.is_junction()), 'RELEASE_MANIFEST_ALIAS')
    _require(manifest_resolved.is_file(), 'RELEASE_MANIFEST_MISSING')

    raw = manifest_resolved.read_bytes()
    actual_manifest_sha = _digest_bytes(raw)
    _require(actual_manifest_sha == expected_manifest_sha256, 'RELEASE_MANIFEST_SHA256_MISMATCH')

    manifest = json.loads(raw)
    _require(isinstance(manifest, dict) and manifest.get('schema') == SCHEMA, 'RELEASE_MANIFEST_SCHEMA_MISMATCH')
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
