#!/bin/sh
set -eu
export GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off GOMAXPROCS=2 CGO_ENABLED=0
export GOMODCACHE=/work/.contractedge-deps/gomod
stage_dir=$(mktemp -d /tmp/ce-product.XXXXXXXX)
stage() {
    name=$1
    shift
    rc=0
    "$@" > "$stage_dir/stdout" 2> "$stage_dir/stderr" || rc=$?
    printf '%s\t%s\t' "$name" "$rc"
    base64 -w0 "$stage_dir/stdout"
    printf '\t'
    base64 -w0 "$stage_dir/stderr"
    printf '\n'
    return "$rc"
}

stage compile sh /work/.contractedge-deps/setup/build.sh || exit 0
stage driver go build -p 2 -mod=readonly -modfile=/tmp/candidate.go.mod -buildvcs=false \
    -o "$stage_dir/scaffold" /opt/ce-product/scaffold.go || exit 0
mkdir "$stage_dir/project"
cd "$stage_dir/project"
stage scaffold "$stage_dir/scaffold" /opt/ce-install.yaml "$stage_dir/project/dist" || exit 0
for flag in false true; do
    stage "$flag" /work/.contractedge-deps/helm/helm template ce-probe dist/chart \
        --namespace project-v4-with-plugins-system --set "networkPolicy.enable=$flag" || true
done
