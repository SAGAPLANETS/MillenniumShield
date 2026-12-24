"""Separate synthetic proof verifier. No real trust root is provisioned."""
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

TEST_PUBLIC_KEY = b"""-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEA4FBFOx1tpbb8UCIomcodq1+N03iei/e3OtNdLmySrqo=
-----END PUBLIC KEY-----"""
# This is intentionally not configurable through CLI, capture files or env.
REAL_ADMISSION = 'DENY_NO_PROVISIONED_EXTERNAL_TRUST_ROOT'

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def deny_real():
    raise PermissionError('MISSING_EXPLICIT_PERMISSION:' + REAL_ADMISSION)

def verify_test(review, signature, capture, expected_scope, nonces):
    """Verify signed fixture bytes and consume once within the test run domain."""
    raw = review.read_bytes()
    if len(raw)>16384 or signature.stat().st_size!=64:
        raise ValueError('SIGNATURE_FORMAT')
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp)
        (root/'pub.pem').write_bytes(TEST_PUBLIC_KEY)
        (root/'review').write_bytes(raw)
        (root/'sig').write_bytes(signature.read_bytes())
        result=subprocess.run(['/usr/bin/openssl','pkeyutl','-verify','-pubin',
                               '-inkey',str(root/'pub.pem'),'-rawin','-in',str(root/'review'),
                               '-sigfile',str(root/'sig')],capture_output=True,timeout=5)
        if result.returncode:
            raise ValueError('INVALID_TEST_SIGNATURE')
    p=json.loads(raw)
    if p['purpose']!='SYNTHETIC_REVIEW_TEST_ONLY' or p['scope_sha256']!=expected_scope:
        raise ValueError('TEST_SCOPE_OR_PURPOSE')
    names=('START.json','MANIFEST.json','1/receipt.json','1/response.bin',
           '2/receipt.json','2/response.bin')
    if p['files']!={n:digest((capture/n).read_bytes()) for n in names}:
        raise ValueError('TEST_CAPTURE_BYTES_CHANGED')
    nonce=p['nonce']
    if not isinstance(nonce,str) or len(nonce)!=64 or any(c not in '0123456789abcdef' for c in nonce):
        raise ValueError('TEST_NONCE_FORMAT')
    nonces.mkdir(exist_ok=True)
    try:
        with (nonces/nonce).open('x') as f:
            f.write(digest(raw)+'\n')
    except FileExistsError as e:
        raise ValueError('TEST_REPLAY') from e
    return 'SYNTHETIC_SIGNATURE_PASS_NO_REAL_AUTHORITY'
