#!/usr/bin/env bash
# Build the AWS Lambda deployment package (Python 3.12, x86_64) into build/lambda/baton-lambda.zip
# Usage: bash scripts/build_lambda.sh
set -euo pipefail
cd "$(dirname "$0")/.."

rm -rf build/lambda
mkdir -p build/lambda/pkg
pip3 install --quiet --disable-pip-version-check --target build/lambda/pkg \
  -r requirements.txt mangum \
  --platform manylinux2014_x86_64 --only-binary=:all: --python-version 3.12 --implementation cp
cp -r app data lambda_handler.py build/lambda/pkg/
find build/lambda/pkg -name "__pycache__" -type d -prune -exec rm -rf {} +
cd build/lambda/pkg
python3 - <<'PY'
import os, zipfile
z = zipfile.ZipFile('../baton-lambda.zip', 'w', zipfile.ZIP_DEFLATED)
for root, _, files in os.walk('.'):
    for f in files:
        path = os.path.join(root, f)
        z.write(path, os.path.relpath(path, '.'))
z.close()
PY
ls -la ../baton-lambda.zip
