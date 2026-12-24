"""Pick an AWS profile and Region exactly like the AWS CLI.

There is no credential code here. botocore already finds credentials; this module only asks it to
look for the profile and the Region in the same order as version 2 of the AWS CLI.

It differs from the CLI in one case, where the CLI's choice can't work: see _region_for_profile.
"""

import logging
import os

import boto3
import botocore.session
from botocore.credentials import JSONFileCache
from botocore.exceptions import UnknownRegionError

__all__ = ["add_aws_args", "session", "session_env", "session_from"]

log = logging.getLogger(__name__)

# setting: (key in the config file, environment variables in order, default, converter)
CLI_ORDER = {
    "profile": (None, ["AWS_PROFILE", "AWS_DEFAULT_PROFILE"], None, None),
    "region": ("region", ["AWS_REGION", "AWS_DEFAULT_REGION"], None, None),
}

# botocore reads these before AWS_PROFILE, so a child command would use them instead of --profile.
KEYS_THAT_BEAT_A_PROFILE = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_ACCOUNT_ID",
    "AWS_SECURITY_TOKEN",
    "AWS_CREDENTIAL_EXPIRATION",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
    "AWS_ROLE_ARN",
    "AWS_ROLE_SESSION_NAME",
)

CREDENTIALS_THAT_BEAT_AWS_PROFILE = ("AWS_ACCESS_KEY_ID", "AWS_WEB_IDENTITY_TOKEN_FILE")

# A profile with one of these brings its own credentials, so it belongs to one AWS partition.
CREDENTIAL_SETTINGS = {
    "aws_access_key_id",
    "credential_process",
    "login_session",
    "role_arn",
    "sso_account_id",
}


def add_aws_args(parser):
    """Add --profile and --region to an argparse parser, spelled like the AWS CLI."""
    group = parser.add_argument_group("AWS")
    group.add_argument("--profile", help="default: AWS_PROFILE, then AWS_DEFAULT_PROFILE")
    group.add_argument(
        "--region", help="default: AWS_REGION, then AWS_DEFAULT_REGION, then the profile's region"
    )


def session_from(args):
    """Return the boto3 session for arguments parsed by a parser from add_aws_args."""
    return session(profile=args.profile, region=args.region)


def session(profile=None, region=None):
    """Return a boto3 session with the profile and Region the AWS CLI would pick.

    A Region from the environment loses to the profile's own when the two are in different partitions.
    """
    core = botocore.session.Session(session_vars=CLI_ORDER, profile=profile)
    if not region:
        region = _region_for_profile(core, typed=bool(profile))
    _share_assumed_roles_with_the_cli(core)
    return boto3.Session(botocore_session=core, region_name=region)


def session_env(session):
    """Return the environment that makes a child command use the same identity and Region."""
    env = dict(os.environ)
    core = session._session
    if core.instance_variables().get("profile"):
        for name in KEYS_THAT_BEAT_A_PROFILE:
            env.pop(name, None)
    # Some SDKs read only one name of each pair, so both always say the same thing.
    if core.profile:
        env["AWS_PROFILE"] = env["AWS_DEFAULT_PROFILE"] = core.profile
    if session.region_name:
        env["AWS_REGION"] = env["AWS_DEFAULT_REGION"] = session.region_name
    return env


def _region_for_profile(core, typed):
    """Return the profile's Region if the one in the environment can't work, else None to follow the CLI.

    Credentials for one partition (commercial, GovCloud, China) are refused in the others, so a
    mismatch there is a leftover variable and never a choice. Within a partition it can be a choice.

    typed: the profile was named in this call, so it beats any credentials in the environment.
    """
    profile = core.profile
    if not typed and any(name in os.environ for name in CREDENTIALS_THAT_BEAT_AWS_PROFILE):
        return None
    settings = core.full_config["profiles"].get(profile, {})
    own = settings.get("region")
    name = next((name for name in CLI_ORDER["region"][1] if name in os.environ), None)
    chosen = os.environ.get(name) if name else None
    if not own or not chosen or own == chosen:
        return None
    try:
        apart = core.get_partition_for_region(own) != core.get_partition_for_region(chosen)
    except UnknownRegionError:
        apart = False
    if apart and CREDENTIAL_SETTINGS & settings.keys():
        log.warning(
            "profile %s: using its own Region %s, because its credentials don't work in %s=%s",
            profile,
            own,
            name,
            chosen,
        )
        return own
    if typed:
        log.warning("profile %s is set to %s, but %s=%s wins", profile, own, name, chosen)
    return None


def _share_assumed_roles_with_the_cli(core):
    """Use the CLI's saved role sessions, so an MFA code typed for `aws` counts here too."""
    profiles = core.full_config["profiles"]
    name, seen = core.profile or "default", set()
    if "role_arn" not in profiles.get(name, {}):
        return
    while name in profiles and name not in seen:
        if profiles[name].get("credential_cache") == "memory":
            return
        seen.add(name)
        name = profiles[name].get("source_profile")
    folder = os.path.expanduser(os.path.join("~", ".aws", "cli", "cache"))
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        return
    if os.access(folder, os.W_OK):
        core.get_component("credential_provider").get_provider("assume-role").cache = JSONFileCache(folder)
