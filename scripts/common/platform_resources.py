"""Look up the names of a deployment's resources (tables, buckets, functions).

The stack publishes names in two JSON parameters, `/{prefix}/deploy/targets` and
`/{prefix}/data/resources`. Before that each name had an SSM parameter of its own,
and a manifest key is that parameter's path without `/{prefix}/`. So callers keep
using the old path, and it works against a stack from before or after the change.

`scripts/common/platform-resources.sh` is the same thing for bash.
"""

from __future__ import annotations

import json
from typing import Any

from botocore.exceptions import ClientError

MANIFEST_PATHS = ("deploy/targets", "data/resources")

# Not published by this stack, or a policy that only allows the old paths. Either
# way the name's own parameter answers, or explains what is wrong.
_NO_MANIFEST = {"ParameterNotFound", "AccessDeniedException"}


def read_resource_name(ssm: Any, path: str) -> str:
    """The value published for ``/{prefix}/{key}``, from a manifest or its own parameter.

    Raises what ``ssm.get_parameter(Name=path)`` raises when neither has it.
    """
    prefix, _, key = path.strip("/").partition("/")
    for manifest in MANIFEST_PATHS:
        value = _read_manifest(ssm, f"/{prefix}/{manifest}").get(key)
        if value:
            return str(value)
    return ssm.get_parameter(Name=path)["Parameter"]["Value"]


def _read_manifest(ssm: Any, name: str) -> dict[str, Any]:
    try:
        return json.loads(ssm.get_parameter(Name=name)["Parameter"]["Value"])
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in _NO_MANIFEST:
            return {}
        raise
