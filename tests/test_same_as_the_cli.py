"""Every test compares the module with the real `aws` command."""

import itertools
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import dont_break_the_chain as chain

KEYS = {"AWS_ACCESS_KEY_ID": "AKIDENV", "AWS_SECRET_ACCESS_KEY": "example"}
FLAGS = [[], ["--profile", "two"], ["--region", "sa-east-1"], ["--profile", "two", "--region", "sa-east-1"]]
SETTINGS = [
    {"AWS_PROFILE": "one"},
    {"AWS_DEFAULT_PROFILE": "three"},
    {"AWS_REGION": "us-east-2"},
    {"AWS_DEFAULT_REGION": "ca-central-1"},
    KEYS,
]


def setups():
    for flags in FLAGS:
        for used in itertools.product([False, True], repeat=len(SETTINGS)):
            yield flags, {k: v for on, some in zip(used, SETTINGS) if on for k, v in some.items()}


def differences(ours, cli):
    def one(setup):
        flags, env = setup
        want, got = cli(flags, **env), ours(flags, **env)
        return None if want == got else f"{flags} {env}: aws used {want!r}, we used {got!r}"

    with ThreadPoolExecutor(8) as pool:
        return [line for line in pool.map(one, setups()) if line]


def test_there_are_128_setups():
    assert len(list(setups())) == 128


def test_installed_cli_is_version_2(aws):
    assert subprocess.check_output([aws.cli, "--version"], text=True).startswith("aws-cli/2.")


def test_tool_signs_with_the_same_key_and_region_as_the_cli(aws):
    assert differences(aws.by_tool, aws.by_cli) == []


def test_ordinary_boto3_differs_from_the_cli_in_39_setups(aws):
    assert len(differences(aws.by_plain_boto3, aws.by_cli)) == 39


def test_child_command_signs_with_the_same_key_and_region_as_the_tool(aws):
    assert differences(aws.by_child, aws.by_cli) == []


def test_aws_login_session_is_used(aws):
    aws.sign_in()
    for run in (aws.by_cli, aws.by_tool, aws.by_child):
        assert run(["--profile", "login"]) == "ASIALOGIN us-west-1"
        assert run(AWS_PROFILE="login") == "ASIALOGIN us-west-1"


def test_role_can_start_from_an_aws_login_session(aws):
    aws.sign_in()
    for run in (aws.by_cli, aws.by_tool, aws.by_child):
        assert run(["--profile", "role-from-login"]) == "ASIAROLE us-west-2"


def test_role_that_wants_mfa_can_start_from_an_aws_login_session(aws):
    aws.sign_in()
    assert aws.by_tool(["--profile", "role-mfa-from-login"], typed="123456\n") == "ASIAROLE us-west-2"
    assert aws.by_cli(["--profile", "role-mfa-from-login"]) == "ASIAROLE us-west-2"
    assert aws.server.codes == ["123456"]


def test_mfa_code_can_come_from_a_pipe(aws):
    """Nobody is at the keyboard: `oathtool ... | mytool` in a job without a terminal."""
    assert aws.by_tool(["--profile", "role-mfa"], typed="654321\n") == "ASIAROLE us-west-1"
    assert aws.by_cli(["--profile", "role-mfa"]) == "ASIAROLE us-west-1"
    assert aws.server.codes == ["654321"]


def test_temporary_keys_that_a_script_saved_in_a_profile(aws):
    saved = aws.home / "credentials"
    saved.write_text(
        "[saved-session]\naws_access_key_id = ASIASAVED\n"
        "aws_secret_access_key = example\naws_session_token = example\n"
    )
    env = {"AWS_SHARED_CREDENTIALS_FILE": str(saved)}
    for run in (aws.by_cli, aws.by_tool, aws.by_child):
        assert run(["--profile", "saved-session"], **env) == "ASIASAVED us-gov-east-1"
    stale = {**env, "AWS_REGION": "us-east-2"}
    assert aws.by_tool(["--profile", "saved-session"], **stale) == "ASIASAVED us-gov-east-1"


def test_credential_process(aws):
    for run in (aws.by_cli, aws.by_tool, aws.by_child):
        assert run(["--profile", "process"]) == "ASIAPROCESS us-gov-east-1"
    assert aws.by_tool(["--profile", "process"], AWS_REGION="us-east-2") == "ASIAPROCESS us-gov-east-1"


def test_expired_aws_login_keys_are_renewed_once_for_tool_and_cli(aws):
    aws.sign_in(keys_last=timedelta(minutes=-1))
    assert aws.by_tool(["--profile", "login"]) == "ASIARENEWED us-west-1"
    assert aws.by_cli(["--profile", "login"]) == "ASIARENEWED us-west-1"
    assert aws.logins_renewed() == 1


def test_role_the_cli_already_assumed_is_reused(aws):
    aws.by_cli(["--profile", "role"])
    assert aws.by_tool(["--profile", "role"]) == "ASIAROLE us-west-1"
    assert aws.roles_assumed() == 1


def test_mfa_code_typed_for_the_cli_is_not_asked_for_again(aws):
    aws.by_cli(["--profile", "role-mfa"], typed="123456\n")
    assert aws.by_tool(["--profile", "role-mfa"]) == "ASIAROLE us-west-1"
    assert aws.roles_assumed() == 1


def test_credential_cache_memory_writes_nothing_to_disk(aws):
    for profile in ("role-memory", "role-behind-memory"):
        assert aws.by_tool(["--profile", profile]) == "ASIAROLE us-west-1"
    assert not (aws.home / ".aws").exists()


def test_role_still_works_when_home_is_read_only(aws):
    aws.home.chmod(0o500)
    try:
        assert aws.by_tool(["--profile", "role"]) == "ASIAROLE us-west-1"
    finally:
        aws.home.chmod(0o700)


def test_child_of_an_explicit_profile_ignores_a_web_identity(aws):
    pod = {"AWS_ROLE_ARN": "arn:aws:iam::111122223333:role/pod", "AWS_WEB_IDENTITY_TOKEN_FILE": __file__}
    assert aws.by_child(["--profile", "two"], **pod) == "AKIDTWO us-west-2"


def test_account_id_leaves_with_the_keys_it_belongs_to(aws):
    show = ["--child", sys.executable, "-c", "import os; print(os.environ.get('AWS_ACCOUNT_ID', 'gone'))"]
    env = {**KEYS, "AWS_ACCOUNT_ID": "111122223333"}
    assert aws.by_tool(["--profile", "two", *show], **env) == "gone"
    assert aws.by_tool(show, **env) == "111122223333"


def test_govcloud_profile_keeps_its_region_when_aws_region_is_commercial(aws):
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION"):
        stale = {name: "us-east-2"}
        assert aws.by_cli(["--profile", "gov"], **stale) == "AKIDGOV us-east-2"
        assert aws.by_tool(["--profile", "gov"], **stale) == "AKIDGOV us-gov-east-1"
        assert aws.said == (
            f"profile gov: using its own Region us-gov-east-1, because its credentials don't work in {name}=us-east-2"
        )


def test_commercial_profile_keeps_its_region_when_aws_region_is_govcloud(aws):
    stale = {"AWS_REGION": "us-gov-west-1", "AWS_DEFAULT_REGION": "us-gov-west-1"}
    assert aws.by_tool(["--profile", "two"], **stale) == "AKIDTWO us-west-2"
    assert aws.by_child(["--profile", "two"], **stale) == "AKIDTWO us-west-2"


def test_region_option_beats_everything_and_says_nothing(aws):
    flags = ["--profile", "gov", "--region", "us-east-2"]
    assert aws.by_tool(flags, AWS_REGION="us-west-1") == aws.by_cli(flags, AWS_REGION="us-west-1")
    aws.by_tool(flags, AWS_REGION="us-west-1")
    assert aws.said == ""


def test_same_partition_follows_the_cli_and_warns(aws):
    assert aws.by_tool(["--profile", "two"], AWS_REGION="us-east-2") == "AKIDTWO us-east-2"
    assert aws.said == "profile two is set to us-west-2, but AWS_REGION=us-east-2 wins"


def test_nothing_is_said_when_nothing_disagrees(aws):
    aws.by_tool(["--profile", "two"], AWS_REGION="us-west-2")
    assert aws.said == ""
    aws.by_tool(AWS_PROFILE="two", AWS_REGION="us-east-2")
    assert aws.said == ""


def test_profile_without_credentials_follows_the_cli(aws, monkeypatch):
    """Its credentials come from the machine, so its Region says nothing about where they work."""
    monkeypatch.setenv("AWS_CONFIG_FILE", str(aws.home / "config"))
    monkeypatch.setenv("AWS_REGION", "us-east-2")
    assert chain.session(profile="region-only").region_name == "us-east-2"


def test_region_that_botocore_does_not_know_follows_the_cli(aws):
    assert aws.by_tool(["--profile", "gov"], AWS_REGION="moon-base-1") == "AKIDGOV moon-base-1"


def test_profile_from_the_environment_keeps_its_region_across_partitions(aws):
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        env = {name: "gov", "AWS_REGION": "us-east-2"}
        assert aws.by_cli(**env) == "AKIDGOV us-east-2"
        assert aws.by_tool(**env) == "AKIDGOV us-gov-east-1"
        assert aws.said.startswith("profile gov: using its own Region us-gov-east-1")
        assert aws.by_child(**env) == "AKIDGOV us-gov-east-1"


def test_access_keys_that_beat_the_profile_bring_their_own_region(aws):
    env = {**KEYS, "AWS_PROFILE": "gov", "AWS_REGION": "us-east-2"}
    assert aws.by_tool(**env) == aws.by_cli(**env) == "AKIDENV us-east-2"
    aws.by_tool(**env)
    assert aws.said == ""


def test_web_identity_that_beats_the_profile_brings_its_own_region(aws, monkeypatch):
    monkeypatch.setenv("AWS_CONFIG_FILE", str(aws.home / "config"))
    monkeypatch.setenv("AWS_PROFILE", "gov")
    monkeypatch.setenv("AWS_REGION", "us-east-2")
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.setenv("AWS_WEB_IDENTITY_TOKEN_FILE", __file__)
    assert chain.session().region_name == "us-east-2"


def test_typed_profile_beats_access_keys_and_keeps_its_region(aws):
    env = {**KEYS, "AWS_REGION": "us-east-2"}
    assert aws.by_tool(["--profile", "gov"], **env) == "AKIDGOV us-gov-east-1"
