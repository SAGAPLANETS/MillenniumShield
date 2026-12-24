"""Offline tests for external Ed25519-signed release manifest binding (Stage 3 D1 + Stage 4 Section 7)."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from development.collectors import release_binding, rest_live_permit as permits


REPO = Path(__file__).resolve().parents[2]
P0_PINS = REPO.parent / 'MS_P0_PUBLIC_REST_20261130' / 'source-integrity.json'
STAGE4_KEY = REPO.parent / 'MS_UNIFIED_STAGE4_20261205' / 'operator_keys' / 'stage4_candidate_ed25519.key.json'


class ReleaseBindingTests(unittest.TestCase):
    def test_rfc8032_ed25519_vectors_and_tamper_resistance(self):
        # RFC 8032 Section 7.1 Test Vector 1 & 2
        sk1 = bytes.fromhex('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60')
        pk1 = bytes.fromhex('d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a')
        sig1 = bytes.fromhex(
            'e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155'
            '5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b'
        )
        self.assertEqual(release_binding.ed25519_public_key(sk1), pk1)
        self.assertEqual(release_binding.ed25519_sign(sk1, b''), sig1)
        self.assertTrue(release_binding.ed25519_verify(pk1, b'', sig1))
        self.assertFalse(release_binding.ed25519_verify(pk1, b'x', sig1))

    def test_signed_v2_manifest_blocks_dual_manifest_sha256_replacement_and_untrusted_signer(self):
        if not P0_PINS.is_file():
            self.skipTest('External source-integrity.json missing in workspace')

        with ExitStack() as stack:
            tmp = Path(stack.enter_context(TemporaryDirectory()))
            # Build a temporary fake repo mirror matching all 79 entries + Stage 4 FCR deltas + runtime file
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

            # Ephemeral operator key + trusted pubkey table
            test_seed = os.urandom(32)
            test_pub = release_binding.ed25519_public_key(test_seed).hex()
            trusted = {'test-anchor-key': test_pub}

            manifest = release_binding.build_manifest(
                fake_repo,
                release_id='rel-test-v2',
                commit_sha='a' * 40,
                frozen_pins_path=P0_PINS,
                runtime_paths=['development/collectors/rest_trial.py'],
                research_paths=[],
                binary_path=bin_file,
                fcr_authorized_deltas=release_binding.STAGE4_FCR_AUTHORIZED_DELTAS,
            )
            m_path = tmp / 'RELEASE_MANIFEST.json'
            m_bytes = json.dumps(manifest, indent=2).encode('utf-8')
            m_path.write_bytes(m_bytes)
            m_sha = sha256(m_bytes).hexdigest()
            sig_path = release_binding.sign_manifest_file(
                m_path, test_seed.hex(), key_id='test-anchor-key',
            )

            # 1) Signed verification passes
            verified = release_binding.verify_manifest(
                fake_repo,
                m_path,
                m_sha,
                frozen_pins_path=P0_PINS,
                expected_release_id='rel-test-v2',
                expected_commit_sha='a' * 40,
                check_git_head=False,
                check_binary=True,
                signature_path=sig_path,
                require_signature=True,
                trusted_pubkeys=trusted,
            )
            self.assertEqual(verified['frozen_core_count'], 79)
            self.assertEqual(verified['schema'], release_binding.SCHEMA_V2)

            # 2) Attack: attacker replaces BOTH manifest AND expected_manifest_sha256 together -> MUST FAIL!
            attacker_bytes = json.dumps(dict(manifest, commit_sha='b' * 40), indent=2).encode('utf-8')
            m_path.write_bytes(attacker_bytes)
            attacker_sha = sha256(attacker_bytes).hexdigest()
            with self.assertRaisesRegex(ValueError, 'RELEASE_SIGNATURE_HASH_MISMATCH|RELEASE_SIGNATURE_INVALID'):
                release_binding.verify_manifest(
                    fake_repo,
                    m_path,
                    attacker_sha,
                    frozen_pins_path=P0_PINS,
                    check_git_head=False,
                    signature_path=sig_path,
                    require_signature=True,
                    trusted_pubkeys=trusted,
                )

            # 3) Attack: attacker also re-signs with rogue key -> MUST FAIL as untrusted or invalid!
            rogue_seed = os.urandom(32)
            rogue_sig = release_binding.sign_manifest_file(
                m_path, rogue_seed.hex(), key_id='rogue-key', signature_path=tmp / 'rogue.sig.json',
            )
            with self.assertRaisesRegex(ValueError, 'RELEASE_SIGNER_UNTRUSTED'):
                release_binding.verify_manifest(
                    fake_repo,
                    m_path,
                    attacker_sha,
                    frozen_pins_path=P0_PINS,
                    check_git_head=False,
                    signature_path=rogue_sig,
                    require_signature=True,
                    trusted_pubkeys=trusted,
                )
            spoof_sig = release_binding.sign_manifest_file(
                m_path, rogue_seed.hex(), key_id='test-anchor-key', signature_path=tmp / 'spoof.sig.json',
            )
            with self.assertRaisesRegex(ValueError, 'RELEASE_SIGNATURE_INVALID'):
                release_binding.verify_manifest(
                    fake_repo,
                    m_path,
                    attacker_sha,
                    frozen_pins_path=P0_PINS,
                    check_git_head=False,
                    signature_path=spoof_sig,
                    require_signature=True,
                    trusted_pubkeys=trusted,
                )

            # 4) Restore valid manifest & tamper runtime file / binary -> fails
            m_path.write_bytes(m_bytes)
            rt.write_text('# tampered runtime\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'RELEASE_RUNTIME_FILE_CHANGED'):
                release_binding.verify_manifest(
                    fake_repo,
                    m_path,
                    m_sha,
                    frozen_pins_path=P0_PINS,
                    check_git_head=False,
                    signature_path=sig_path,
                    require_signature=True,
                    trusted_pubkeys=trusted,
                )
            rt.write_text('# runtime test copy\n', encoding='utf-8')

            bin_file.write_bytes(b'MZ_TAMPERED')
            with self.assertRaisesRegex(ValueError, 'RELEASE_BINARY_HASH_MISMATCH'):
                release_binding.verify_manifest(
                    fake_repo,
                    m_path,
                    m_sha,
                    frozen_pins_path=P0_PINS,
                    check_git_head=False,
                    check_binary=True,
                    signature_path=sig_path,
                    require_signature=True,
                    trusted_pubkeys=trusted,
                )

            # 5) Ledger binds release_id + manifest_sha256 immutably
            stack.enter_context(patch.multiple(permits, ROOT=tmp / 'rt', GRANTS=tmp / 'rt' / 'grants', RUNS=tmp / 'rt' / 'runs', FEEDS=tmp / 'rt' / 'feeds'))
            stack.enter_context(patch.object(permits, 'ordinary_desktop'))
            grant = permits.issue(
                'TEST-REL-BIND-01', 60, 20, run_scope='candles-only',
                release_binding={
                    'release_id': 'rel-test-v2',
                    'manifest_path': str(m_path),
                    'manifest_sha256': m_sha,
                    'commit_sha': 'a' * 40,
                },
            )
            ledger = permits.Ledger(grant['grant_id'], create=True)
            self.assertEqual(ledger.status()['release_id'], 'rel-test-v2')
            self.assertEqual(ledger.status()['release_manifest_sha256'], m_sha)


if __name__ == '__main__':
    unittest.main(verbosity=2)
