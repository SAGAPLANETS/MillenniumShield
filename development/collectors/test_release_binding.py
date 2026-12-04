"""Offline tests for external, non-self-referencing release manifest binding (Stage 3 D1 fix)."""

from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from development.collectors import release_binding, rest_live_permit as permits


REPO = Path(__file__).resolve().parents[2]
P0_PINS = REPO.parent / 'MS_P0_PUBLIC_REST_20261130' / 'source-integrity.json'


class ReleaseBindingTests(unittest.TestCase):
    def test_build_and_verify_external_manifest_blocks_tampering_and_substitution(self):
        if not P0_PINS.is_file():
            self.skipTest('External source-integrity.json missing in workspace')

        with ExitStack() as stack:
            tmp = Path(stack.enter_context(TemporaryDirectory()))
            # Build a temporary fake repo mirror with 79 frozen + 1 runtime file to test tampering safely
            fake_repo = tmp / 'repo'
            fake_repo.mkdir()
            pins_doc = json.loads(P0_PINS.read_bytes())
            for item in pins_doc['frozen']:
                p = fake_repo / item['path']
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes((REPO / item['path']).read_bytes())
            rt = fake_repo / 'development' / 'collectors' / 'rest_trial.py'
            rt.parent.mkdir(parents=True, exist_ok=True)
            rt.write_text('# runtime test copy\n', encoding='utf-8')
            bin_file = tmp / 'CommandCenter.exe'
            bin_file.write_bytes(b'MZ_FAKE_BINARY')

            manifest = release_binding.build_manifest(
                fake_repo,
                release_id='rel-test-1',
                commit_sha='a' * 40,
                frozen_pins_path=P0_PINS,
                runtime_paths=['development/collectors/rest_trial.py'],
                research_paths=[],
                binary_path=bin_file,
            )
            m_path = tmp / 'RELEASE_MANIFEST.json'
            m_bytes = json.dumps(manifest, indent=2).encode('utf-8')
            m_path.write_bytes(m_bytes)
            m_sha = sha256(m_bytes).hexdigest()

            # Valid verification passes
            verified = release_binding.verify_manifest(
                fake_repo,
                m_path,
                m_sha,
                frozen_pins_path=P0_PINS,
                expected_release_id='rel-test-1',
                expected_commit_sha='a' * 40,
                check_git_head=False,
                check_binary=True,
            )
            self.assertEqual(verified['frozen_core_count'], 79)

            # Substituting manifest with different file/hash fails
            m_path.write_text(json.dumps(dict(manifest, commit_sha='b' * 40)), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'RELEASE_MANIFEST_SHA256_MISMATCH'):
                release_binding.verify_manifest(
                    fake_repo, m_path, m_sha, frozen_pins_path=P0_PINS, check_git_head=False
                )

            # Restore manifest, tamper runtime file -> fails
            m_path.write_bytes(m_bytes)
            rt.write_text('# tampered runtime\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'RELEASE_RUNTIME_FILE_CHANGED'):
                release_binding.verify_manifest(
                    fake_repo, m_path, m_sha, frozen_pins_path=P0_PINS, check_git_head=False
                )
            rt.write_text('# runtime test copy\n', encoding='utf-8')

            # Tamper native binary -> fails when check_binary=True
            bin_file.write_bytes(b'MZ_TAMPERED')
            with self.assertRaisesRegex(ValueError, 'RELEASE_BINARY_HASH_MISMATCH'):
                release_binding.verify_manifest(
                    fake_repo, m_path, m_sha, frozen_pins_path=P0_PINS, check_git_head=False, check_binary=True
                )

            # Grant binds release_id + manifest_sha256 immutably
            stack.enter_context(patch.multiple(permits, ROOT=tmp / 'rt', GRANTS=tmp / 'rt' / 'grants', RUNS=tmp / 'rt' / 'runs', FEEDS=tmp / 'rt' / 'feeds'))
            stack.enter_context(patch.object(permits, 'ordinary_desktop'))
            grant = permits.issue(
                'TEST-REL-BIND-01', 60, 20, run_scope='candles-only',
                release_binding={
                    'release_id': 'rel-test-1',
                    'manifest_path': str(m_path),
                    'manifest_sha256': m_sha,
                    'commit_sha': 'a' * 40,
                },
            )
            ledger = permits.Ledger(grant['grant_id'], create=True)
            self.assertEqual(ledger.status()['release_id'], 'rel-test-1')
            self.assertEqual(ledger.status()['release_manifest_sha256'], m_sha)


if __name__ == '__main__':
    unittest.main(verbosity=2)
