"""Check the local HTTP login page."""

import http.client

conn = http.client.HTTPConnection("127.0.0.1", 8780, timeout=4)
conn.request("GET", "/login/")
status = conn.getresponse().status
conn.close()
raise SystemExit(0 if status == 200 else 1)
