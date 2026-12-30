"""The two readers of resource names, scripts/common/platform-resources.sh and platform_resources.py.

A name is in one of two JSON manifests, or in an SSM parameter of its own on a
stack from before the manifests. The scripts and the stack deploy separately, so
both readers must work against either, and must not mistake an AWS failure for
"this name is not published": the deploy scripts skip on the latter.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

COMMON = Path(__file__).resolve().parents[3] / "scripts" / "common"
sys.path.insert(0, str(COMMON))

from platform_resources import read_resource_name  # noqa: E402

USERS = "/p/users/users-table-name"
WORKER = "/p/kb-sync/worker-function-name"
MANIFESTS = {
    "/p/deploy/targets": json.dumps({"schemaVersion": 1, "kb-sync/worker-function-name": "new-worker"}),
    "/p/data/resources": json.dumps({"schemaVersion": 1, "users/users-table-name": "new-users"}),
}

# name -> (parameters, errors by path, the path asked for, the value or the failure)
CASES = {
    "from the deploy manifest": (MANIFESTS, {}, WORKER, "new-worker"),
    "from the data manifest": (MANIFESTS, {}, USERS, "new-users"),
    "the manifest wins over the old parameter": ({**MANIFESTS, USERS: "old-users"}, {}, USERS, "new-users"),
    "a stack from before the manifests": ({USERS: "old-users"}, {}, USERS, "old-users"),
    "a name only the old parameter has": ({**MANIFESTS, "/p/gateway/id": "gw"}, {}, "/p/gateway/id", "gw"),
    "a policy that only allows the old paths": (
        {USERS: "old-users"},
        {path: "AccessDeniedException" for path in MANIFESTS}, USERS, "old-users",
    ),
    "published nowhere": (MANIFESTS, {}, "/p/push-sender/function-name", KeyError),
    "a throttled manifest": ({USERS: "old-users"}, {"/p/deploy/targets": "ThrottlingException"}, USERS, OSError),
    "a denied old parameter": ({}, {USERS: "AccessDeniedException"}, USERS, OSError),
}

FAKE_AWS = """#!/usr/bin/env python3
import json, os, sys
state = json.loads(os.environ["FAKE_SSM"])
name = sys.argv[sys.argv.index("--name") + 1]
code = state["errors"].get(name) or (None if name in state["parameters"] else "ParameterNotFound")
if code:
    print(f"An error occurred ({code}) when calling the GetParameter operation", file=sys.stderr)
    sys.exit(254)
print("a CLI warning", file=sys.stderr)
print(state["parameters"][name])
"""


class _Ssm:
    def __init__(self, parameters, errors):
        self.parameters, self.errors = parameters, errors

    def get_parameter(self, Name):
        code = self.errors.get(Name) or (None if Name in self.parameters else "ParameterNotFound")
        if code:
            raise ClientError({"Error": {"Code": code, "Message": Name}}, "GetParameter")
        return {"Parameter": {"Value": self.parameters[Name]}}


@pytest.mark.parametrize("parameters, errors, path, expected", CASES.values(), ids=CASES)
def test_python_reader(parameters, errors, path, expected):
    if isinstance(expected, str):
        assert read_resource_name(_Ssm(parameters, errors), path) == expected
        return
    with pytest.raises(ClientError) as raised:
        read_resource_name(_Ssm(parameters, errors), path)
    not_found = raised.value.response["Error"]["Code"] == "ParameterNotFound"
    assert not_found == (expected is KeyError)


@pytest.mark.skipif(not (shutil.which("bash") and shutil.which("jq")), reason="needs bash and jq")
@pytest.mark.parametrize("parameters, errors, path, expected", CASES.values(), ids=CASES)
def test_bash_reader(tmp_path, parameters, errors, path, expected):
    fake = tmp_path / "aws"
    fake.write_text(FAKE_AWS)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    result = subprocess.run(
        ["bash", "-c", f'set -euo pipefail; source "{COMMON}/platform-resources.sh"; '
                       f'NAME="$(read_resource_name "{path}" us-west-2)"; echo "$NAME"'],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "FAKE_SSM": json.dumps({"parameters": parameters, "errors": errors})},
        capture_output=True, text=True, check=False,
    )
    if isinstance(expected, str):
        assert (result.returncode, result.stdout) == (0, f"{expected}\n"), result.stderr
    else:
        assert result.returncode == (4 if expected is KeyError else 1)
        assert "An error occurred" in result.stderr
