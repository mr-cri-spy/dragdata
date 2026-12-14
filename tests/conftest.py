import os

# The shared API app is exercised by many requests from a single test client. The rate
# limiter is tested with its own instances in tests/test_http_security.py, so it is
# switched off here before dragdata.api is imported.
os.environ.setdefault("DRAGDATA_RATE_LIMIT_PER_MINUTE", "0")
