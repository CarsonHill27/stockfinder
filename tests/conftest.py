"""Keep test imports, caches and config writes out of the real user profile."""
import os
import tempfile

_profile = tempfile.TemporaryDirectory(prefix="stockfinder-tests-", ignore_cleanup_errors=True)
os.environ["STOCKFINDER_HOME"] = _profile.name
