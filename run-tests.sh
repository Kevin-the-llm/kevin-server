#!/bin/sh
# Runs each test file in its own Python. Several services read their settings
# from the environment at import time, so their tests cannot share a process.
set -e
cd "$(dirname "$0")"
failed=""
for test_file in tests/test_*.py; do
    if ! python3 -m unittest "$test_file"; then
        failed="$failed $test_file"
    fi
done
if [ -n "$failed" ]; then
    echo "Failed:$failed"
    exit 1
fi
echo "All test files passed."
