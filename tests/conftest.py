"""A fake AWS on localhost. Its STS answers with the access key and Region that signed the request."""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest
from awscrt.crypto import EC, ECExportFormat, ECType

TOOL = Path(__file__).with_name("tool.py")
PLAIN_TOOL = Path(__file__).with_name("plain_tool.py")
CONFIG = """
[default]
region = eu-west-1
aws_access_key_id = AKIDDEFAULT
aws_secret_access_key = example
[profile one]
region = us-west-1
aws_access_key_id = AKIDONE
aws_secret_access_key = example
[profile two]
region = us-west-2
aws_access_key_id = AKIDTWO
aws_secret_access_key = example
[profile three]
region = ap-south-1
aws_access_key_id = AKIDTHREE
aws_secret_access_key = example
[profile gov]
region = us-gov-east-1
aws_access_key_id = AKIDGOV
aws_secret_access_key = example
[profile region-only]
region = us-gov-east-1
[profile role]
region = us-west-1
role_arn = arn:aws:iam::111122223333:role/example
source_profile = one
[profile role-mfa]
region = us-west-1
role_arn = arn:aws:iam::111122223333:role/example
source_profile = one
mfa_serial = arn:aws:iam::111122223333:mfa/example
[profile role-memory]
region = us-west-1
role_arn = arn:aws:iam::111122223333:role/example
source_profile = one
credential_cache = memory
[profile role-behind-memory]
region = us-west-1
role_arn = arn:aws:iam::111122223333:role/second
source_profile = role-memory
[profile login]
region = us-west-1
login_session = arn:aws:iam::111122223333:user/example
[profile role-mfa-from-login]
region = us-west-2
role_arn = arn:aws:iam::111122223333:role/example
source_profile = login
mfa_serial = arn:aws:iam::111122223333:mfa/example
[profile saved-session]
region = us-gov-east-1
[profile process]
region = us-gov-east-1
credential_process = cat {home}/process.json
[profile role-from-login]
region = us-west-2
role_arn = arn:aws:iam::111122223333:role/example
source_profile = login
"""


class FakeAWS(BaseHTTPRequestHandler):
    def do_POST(self):
        sent = self.rfile.read(int(self.headers["Content-Length"])).decode()
        if self.path == "/v1/token":
            return self.renew_login()
        form = parse_qs(sent)
        action = form["Action"][0]
        key, region = re.search(r"Credential=(\w+)/\d+/([\w-]+)/", self.headers["Authorization"]).groups()
        self.server.actions.append(action)
        self.server.codes += form.get("TokenCode", [])
        if action == "AssumeRole":
            until = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            result = (
                "<Credentials><AccessKeyId>ASIAROLE</AccessKeyId><SecretAccessKey>example</SecretAccessKey>"
                f"<SessionToken>example</SessionToken><Expiration>{until}</Expiration></Credentials>"
                "<AssumedRoleUser><Arn>arn:aws:sts::111122223333:assumed-role/example/x</Arn>"
                "<AssumedRoleId>AROA:x</AssumedRoleId></AssumedRoleUser>"
            )
        else:
            result = f"<Arn>{key} {region}</Arn><UserId>x</UserId><Account>111122223333</Account>"
        body = f"<{action}Response><{action}Result>{result}</{action}Result></{action}Response>".encode()
        self.answer("text/xml", body)

    def renew_login(self):
        self.server.actions.append("RenewLogin")
        keys = {"accessKeyId": "ASIARENEWED", "secretAccessKey": "example", "sessionToken": "example"}
        renewed = {"accessToken": keys, "tokenType": "x", "expiresIn": 3600, "refreshToken": "example"}
        self.answer("application/json", json.dumps(renewed).encode())

    def answer(self, content_type, body):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def new_private_key():
    der = EC.new_generate(ECType.P_256).export_key(ECExportFormat.SEC1)
    return base64.b64encode(der).decode()


class Aws:
    """Runs commands with only the AWS settings a test asks for."""

    def __init__(self, home, server):
        self.home, self.server = home, server
        self.said = ""
        self.cli = shutil.which("aws")
        config = home / "config"
        config.write_text(CONFIG.replace("{home}", str(home)))
        session = {"AccessKeyId": "ASIAPROCESS", "SecretAccessKey": "example", "SessionToken": "example"}
        (home / "process.json").write_text(json.dumps({"Version": 1, **session}))
        self.base = {
            "HOME": str(home),
            "PATH": os.environ["PATH"],
            "AWS_CONFIG_FILE": str(config),
            "AWS_SHARED_CREDENTIALS_FILE": str(home / "no-such-file"),
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_ENDPOINT_URL_STS": f"http://127.0.0.1:{server.server_port}",
            "AWS_ENDPOINT_URL_SIGNIN": f"http://127.0.0.1:{server.server_port}",
        }

    def run(self, command, env, typed=None):
        source = {"input": typed} if typed is not None else {"stdin": subprocess.DEVNULL}
        done = subprocess.run(
            command,
            check=False,
            env={**self.base, **env},
            capture_output=True,
            text=True,
            start_new_session=True,
            **source,
        )
        assert done.returncode == 0, done.stderr
        self.said = done.stderr.strip()
        return done.stdout.strip().splitlines()[-1]

    def identity(self, *flags):
        return [self.cli, "sts", "get-caller-identity", "--query", "Arn", "--output", "text", *flags]

    def by_cli(self, flags=(), typed=None, **env):
        return self.run(self.identity(*flags), env, typed)

    def by_tool(self, flags=(), typed=None, **env):
        return self.run([sys.executable, TOOL, *flags], env, typed)

    def by_plain_boto3(self, flags=(), **env):
        return self.run([sys.executable, PLAIN_TOOL, *flags], env)

    def by_child(self, flags=(), **env):
        return self.run([sys.executable, TOOL, *flags, "--child", *self.identity()], env)

    def sign_in(self, keys_last=timedelta(hours=1)):
        """Leave behind what `aws login` saves, with made-up keys."""
        until = (datetime.now(timezone.utc) + keys_last).strftime("%Y-%m-%dT%H:%M:%SZ")
        keys = {"accessKeyId": "ASIALOGIN", "secretAccessKey": "example", "sessionToken": "example"}
        saved = {
            "accessToken": {**keys, "accountId": "111122223333", "expiresAt": until},
            "refreshToken": "example",
            "dpopKey": new_private_key(),
            "clientId": "example",
        }
        folder = self.home / ".aws" / "login" / "cache"
        folder.mkdir(parents=True)
        name = hashlib.sha256(b"arn:aws:iam::111122223333:user/example").hexdigest()
        (folder / f"{name}.json").write_text(json.dumps(saved))

    def roles_assumed(self):
        return self.server.actions.count("AssumeRole")

    def logins_renewed(self):
        return self.server.actions.count("RenewLogin")


@pytest.fixture
def aws(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeAWS)
    server.actions, server.codes = [], []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield Aws(tmp_path, server)
    server.shutdown()
    server.server_close()
