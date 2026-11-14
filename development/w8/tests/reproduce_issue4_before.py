"""Run the prior, SHA-pinned review function with deliberately fake local records."""
import hashlib,importlib.util,json,sys,tempfile
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
p=Path(sys.argv[1])
assert hashlib.sha256(p.read_bytes()).hexdigest()=='f171e6c7610ca77cfc2137c202daf96cc9127881ce1467c0efe967aa4da8b5c1'
spec=importlib.util.spec_from_file_location('prior',p)
old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp);now=datetime.now(timezone.utc).isoformat()
    receipt=dict(response_received_utc=now,request_started_utc=now)
    old.put(root/'START.json',dict(machine_claim='fake',scope_sha256='fake',started_utc=now))
    old.put(root/'MANIFEST.json',dict(scope_sha256='fake',records=[dict(receipt=receipt)]*2))
    review=root/'review.json'
    old.put(review,dict(decision='ACCEPT_LOCAL_CAPTURE_FOR_RESEARCH',purpose='FORWARD_INPUT',
        review_record_id='UNVERIFIED_FAKE_REVIEW',external_approval_record_id='UNVERIFIED_FAKE_APPROVAL',
        executor_identity='fake',scope_sha256='fake',reviewed_at=now,
        manifest_sha256=old.sha(root/'MANIFEST.json'),start_sha256=old.sha(root/'START.json')))
    assert old.reviewed_capture(root,review,old.sha(review),SimpleNamespace(time=datetime.fromisoformat),
        SimpleNamespace(strict=json.loads,NOW=lambda:now),purpose='FORWARD_INPUT')['review_record_id']=='UNVERIFIED_FAKE_REVIEW'
    print('SELF_AUTHORED_REVIEW_ACCEPTED_WITHOUT_TRUSTED_ROOT')
