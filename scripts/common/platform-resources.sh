#!/usr/bin/env bash
# Look up the names of a deployment's resources (tables, buckets, functions).
#
# The stack publishes names in two JSON parameters, /{prefix}/deploy/targets and
# /{prefix}/data/resources. Before that each name had an SSM parameter of its own,
# and a manifest key is that parameter's path without /{prefix}/. So callers keep
# using the old path, and it works against a stack from before or after the change.
#
# scripts/common/platform_resources.py is the same thing for Python.
#
#   source scripts/common/platform-resources.sh
#   NAME="$(read_resource_name "/my-prefix/users/users-table-name" "$AWS_REGION")"
#
# Prints the name. Returns 4 when the stack publishes no such name and 1 on any
# other failure, with what AWS said on stderr.

# Prints the value and returns 0, or prints AWS's error and returns 4 (no such
# parameter), 5 (not allowed) or 1 (anything else).
_read_ssm_parameter() {
    local err out status=0
    err="$(mktemp)"
    out="$(aws ssm get-parameter --region "$2" --name "$1" \
        --query 'Parameter.Value' --output text 2>"$err")" || status=1
    if [[ "$status" -ne 0 ]]; then
        out="$(cat "$err")"
        case "$out" in
            *ParameterNotFound*) status=4 ;;
            *AccessDenied*)      status=5 ;;
        esac
    fi
    rm -f "$err"
    printf '%s\n' "$out"
    return "$status"
}

read_resource_name() {
    local path="$1" region="$2"
    local rest="${path#/}"
    local prefix="${rest%%/*}" key="${rest#*/}"
    local manifest out value status

    for manifest in deploy/targets data/resources; do
        status=0
        out="$(_read_ssm_parameter "/${prefix}/${manifest}" "$region")" || status=$?
        # No manifest, or a policy that only allows the old paths: the name's
        # own parameter answers, or explains what is wrong.
        [[ "$status" -eq 4 || "$status" -eq 5 ]] && continue
        if [[ "$status" -ne 0 ]]; then
            echo "$out" >&2
            return 1
        fi
        value="$(jq -r --arg key "$key" '.[$key] // empty' <<<"$out")" || return 1
        if [[ -n "$value" ]]; then
            printf '%s\n' "$value"
            return 0
        fi
    done

    status=0
    out="$(_read_ssm_parameter "$path" "$region")" || status=$?
    if [[ "$status" -ne 0 ]]; then
        echo "$out" >&2
        [[ "$status" -eq 4 ]] && return 4
        return 1
    fi
    printf '%s\n' "$out"
}
