#!/usr/bin/env bash
set -euo pipefail
umask 077

viewer_commit=0a98800a54fe53f2704d0f8bdaa640d6e8045c91
api_commit=7b9daeba11e024e1d56aacc0cd38aa1bfb46601d
root=/srv/tailormap-releases/tts-12.9.4-lt3
node_image=node:24.22.2
maven_image=maven:3.10.0-eclipse-temurin-25-noble

if [[ $(hostname -s) == LT4* || $(hostname -s) == lt4* ]]; then
  printf '%s\n' 'Voer deze opdracht uit op LT3.' >&2
  exit 1
fi

if ! docker container inspect tailormap-dev tailormap-stage >/dev/null 2>&1; then
  printf '%s\n' 'De LT3-containers tailormap-dev en tailormap-stage zijn hier niet gevonden.' >&2
  exit 1
fi

mkdir -p "$root"
work=$(mktemp -d "$root/prepare-XXXXXXXX")
mkdir "$work/viewer" "$work/api" "$work/m2"
printf 'Werkmap: %s\n' "$work"

checkout() {
  local name=$1 commit=$2 destination="$work/$1"
  git -C "$destination" init -q
  git -C "$destination" fetch -q --depth=1 "https://github.com/The-Tracking-Solution/tailormap-$name.git" "$commit"
  git -C "$destination" checkout -q --detach FETCH_HEAD
  [[ $(git -C "$destination" rev-parse HEAD) == "$commit" ]]
}

build_image() {
  local tag=$1
  if ! docker image inspect "$tag" >/dev/null 2>&1; then
    docker pull "$tag" >&2
  fi
  docker image inspect --format '{{.Id}}' "$tag"
}

printf '%s\n' '[1/3] Gepinde broncode en bouwimages ophalen'
checkout viewer "$viewer_commit"
checkout api "$api_commit"
node_id=$(build_image "$node_image")
maven_id=$(build_image "$maven_image")

printf '%s\n' '[2/3] Viewer NL/EN/DE bouwen'
if ! docker run --rm --cpus=2 --memory=5g --memory-swap=5g \
  --env NODE_OPTIONS=--max-old-space-size=3584 --env NG_BUILD_MAX_WORKERS=1 --env CI=true \
  --mount "type=bind,src=$work/viewer,dst=/work" --workdir /work "$node_id" \
  bash -euc 'npm ci --no-audit --no-fund && ./node_modules/.bin/ng build app --configuration=production --localize' \
  >"$work/viewer-build.log" 2>&1; then
  tail -n 35 "$work/viewer-build.log" >&2
  exit 1
fi
for language in nl en de; do
  test -s "$work/viewer/dist/app/browser/$language/index.html"
done

printf '%s\n' '[3/3] API bouwen en gerichte tests uitvoeren'
if ! docker run --rm --cpus=2 --memory=5g --memory-swap=5g \
  --mount "type=bind,src=$work/api,dst=/work" --mount "type=bind,src=$work/m2,dst=/root/.m2" \
  --workdir /work "$maven_id" \
  mvn -B -ntp -Ddocker.skip=true -DskipQA=true \
    -Dtest=TtsStartPositionMigrationsTest,PersonalStartExtentServiceTest,PersonalStartPositionAdminControllerTest,SqlDateSerializerTest \
    -DincludeScope=runtime -Dmdep.outputFile=/work/target/runtime-classpath.txt package dependency:build-classpath \
  >"$work/api-build.log" 2>&1; then
  tail -n 45 "$work/api-build.log" >&2
  exit 1
fi
test -s "$work/api/target/tailormap-api.jar"
test -s "$work/api/target/runtime-classpath.txt"
(
  cd "$work"
  sha256sum api/target/tailormap-api.jar api/target/runtime-classpath.txt > checksums.sha256
)
{
  printf 'viewer_commit=%s\napi_commit=%s\n' "$viewer_commit" "$api_commit"
  printf 'node_image_id=%s\nmaven_image_id=%s\n' "$node_id" "$maven_id"
  cat "$work/checksums.sha256"
} > "$work/prepared.txt"
printf 'BUILT_NOT_ACTIVE %s\n' "$work/prepared.txt"
