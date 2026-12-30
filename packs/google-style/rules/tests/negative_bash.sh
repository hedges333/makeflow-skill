#!/usr/bin/env bash

deploy_release() {
  local target_dir="$1"
  local status_label
  status_label="$(printf '%s' "${target_dir}")"
  target_dir="${status_label}"
  local -a cmd=("echo" "${target_dir}")
  cd "${target_dir}" || return 1 # checked cd with comment
  rm -rf "${target_dir}"
  "${cmd[@]}"
}
