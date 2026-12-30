#!/usr/bin/env bash

deploy_release() {
  local base_dir="$1"
  echo "${base_dir}"
  target_dir="${base_dir}/out"
  cd "${target_dir}" # trailing comment should not bypass unchecked cd
  rm -rf $target_dir
  eval "echo ${target_dir}"
}
