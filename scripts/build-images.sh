#!/bin/sh
# Builds one image per service. With --push it also pushes them, tagged with
# the version given, to the GitHub Container Registry.
#   scripts/build-images.sh 1.2.0          build only
#   scripts/build-images.sh 1.2.0 --push   build and push
set -e
cd "$(dirname "$0")/.."

version="$1"
push_flag="$2"
registry="ghcr.io/kevin-the-llm"
services="debug-drop errand-runner home-guard image-mcp kiwix-mcp memory-mcp"

if [ -z "$version" ]; then
    echo "usage: $0 VERSION [--push]"
    exit 2
fi

for service in $services; do
    image="$registry/$service:$version"
    echo "Building $image"
    # The source label links the package to this repo on GitHub.
    docker build --pull --tag "$image" \
        --label "org.opencontainers.image.source=https://github.com/kevin-the-llm/kevin-server" \
        --label "org.opencontainers.image.licenses=Apache-2.0" \
        "$service"
    if [ "$push_flag" = "--push" ]; then
        docker push "$image"
    fi
done
