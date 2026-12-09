#!/usr/bin/env bash

set -e
shopt -s globstar

package=xray_rpc
grpcio_version=$(
    sed -nE 's/^[[:space:]]*"grpcio==([^"]+)".*/\1/p' \
    /usr/local/src/bypasshub/bypasshub/pyproject.toml
)

python - <<EOF
import urllib.request as u

u.urlretrieve(
    "https://github.com/XTLS/Xray-core/archive/refs/tags/v$XRAY_VERSION.tar.gz",
    "v$XRAY_VERSION.tar.gz",
)
EOF
tar xf v$XRAY_VERSION.tar.gz

mkdir $package
pip install --no-cache-dir "grpcio-tools==$grpcio_version"
pip install --no-cache-dir --editable /usr/local/src/bypasshub/bypasshub/
python -m grpc_tools.protoc \
    --python_out $package \
    --grpc_python_out $package \
    --proto_path Xray-core-$XRAY_VERSION \
    Xray-core-$XRAY_VERSION/**/*.proto

# The `protobuf` doesn't support relative imports in generated modules.
# Therefore, relative import statements should be replaced with absolute import.
# See https://github.com/protocolbuffers/protobuf/issues/1491
sed -i -E \
    -e "s/(from\s+)(.*)(pb2)$/\1$package.\2\3/g" \
    -e "s/(importlib.import_module\(')(.*)('\))/\1$package.\2\3/g" \
    $package/**/*.py

cat > pyproject.toml <<EOF
[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"

[project]
name = '$package'
version = '$XRAY_VERSION'

[tool.setuptools]
packages = ['$package']
EOF

pip install .
pip uninstall -y grpcio-tools
mv $package /usr/local/lib/python*/site-packages
