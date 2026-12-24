# dont-break-the-chain

Your boto3 tool picks its AWS profile and Region like the AWS CLI, except where the CLI's choice can't work.

Anyone with a working `aws` has already configured your tool. Their profiles, `aws login`, SSO, MFA and environment
variables all count, and there are no new names to learn.

```
uv pip install dont-break-the-chain
```

```python
import argparse
import subprocess

import dont_break_the_chain as chain

parser = argparse.ArgumentParser()
chain.add_aws_args(parser)  # --profile and --region
args = parser.parse_args()

session = chain.session_from(args)  # an ordinary boto3 session
s3 = session.client("s3")

subprocess.run(["aws", "s3", "ls"], env=chain.session_env(session))  # same identity, same Region
```

For a one-file script, `uv run --with dont-break-the-chain mytool.py` is enough. The script still imports the module
itself; it doesn't change boto3 for code that didn't ask.

No argparse? `chain.session()` and `chain.session(profile="dev", region="us-west-2")` do the same job.

## Why

boto3 and version 2 of the AWS CLI read the same settings in a different order:

| You set | `aws` uses | boto3 uses |
|---|---|---|
| only `AWS_REGION` | `AWS_REGION` | the config file, as if you had set nothing |
| `AWS_REGION` and `AWS_DEFAULT_REGION` | `AWS_REGION` | `AWS_DEFAULT_REGION` |
| `AWS_PROFILE` and `AWS_DEFAULT_PROFILE` | `AWS_PROFILE` | `AWS_DEFAULT_PROFILE` |

So you check your account with `aws sts get-caller-identity`, run your Python script in the same shell, and
the script works somewhere else. The tests sign a request in 128 combinations of options and variables. Ordinary
boto3 code used a different key or Region from `aws` in 39 of them. This module matched in all 128.

AWS [changed the order in CLI 2.0.0](https://github.com/aws/aws-cli/blob/v2/CHANGELOG.rst) and
[won't change it in boto3 1.x](https://github.com/boto/boto3/issues/2574), because existing scripts depend on it.

Ben Kehoe's [boto3 Sessions, and Why You Should Use Them](https://ben11kehoe.medium.com/boto3-sessions-and-why-you-should-use-them-9b094eb5ca8e)
recommends a `--profile` option on every Python command-line tool, so it matches the AWS CLI. This module does
that, and covers the variables where boto3 and the CLI still disagree.

## Where it differs from the CLI

You type `--profile my-govcloud`, and an old `AWS_REGION=us-east-1` is still set in your shell. The CLI sends
your GovCloud credentials to us-east-1, where AWS refuses them. This module uses the profile's own Region and
says so on stderr:

```
profile my-govcloud: using its own Region us-gov-east-1, because its credentials don't work in AWS_REGION=us-east-1
```

It does the same for a profile from `AWS_PROFILE`, unless access keys or a web identity in the environment beat
that profile.

This applies only when the two Regions are in different AWS partitions, such as commercial and GovCloud. Within
one partition you might mean it, so `AWS_REGION` wins, as it does in the CLI. With `--profile` you get a warning:

```
profile dev is set to us-west-2, but AWS_REGION=us-east-1 wins
```

`--region` beats everything. Both messages go through Python's `logging`, under the name `dont_break_the_chain`.

## How it works

It has no credential code. botocore accepts a different lookup order through `session_vars`, and this module
passes the CLI's order. SSO, `aws login`, assumed
roles, `credential_process` and instance roles are still botocore's job.

**`aws login`.** boto3 can use these sessions from version 1.41, if the `awscrt` package is there. Installing this
module installs both. Sign in once with `aws login`, and `aws` and your tool share the session. When its short-lived
keys run out, whichever runs next renews them for both. A role can use an `aws login` profile as its source.
You don't need a second profile that wraps the CLI in `credential_process`.

**Assumed roles.** The CLI saves assumed-role sessions in `~/.aws/cli/cache`. This module reads and writes the
same files, so an MFA code you typed for `aws` works here too. In a job without a terminal, the code can come from a
pipe: `oathtool ... | mytool`. If any profile in the role chain sets
`credential_cache = memory`, nothing is written to disk.

**Child commands.** `session_env` sets both names of each pair, because some SDKs read only one. If you chose
a profile by name, it also removes access keys and web identity settings from the child's environment. Those
would beat the profile.

## Good to know

- A leftover `AWS_REGION` in your shell now applies to your Python tool too, as it does to `aws`.
- `aws login` needs a browser at least every 12 hours. A job with nobody there can still do without access keys: use
  the role of the AWS service it runs on, OIDC in GitHub Actions, or
  [IAM Roles Anywhere](https://docs.aws.amazon.com/rolesanywhere/latest/userguide/credential-helper.html) on your own
  machine. Roles Anywhere works through `credential_process`.
- It matches version 2 of the CLI. Version 1 uses boto3's order.
- It adds `--profile` and `--region`, and none of the CLI's other global options.
- `session_env` is for sessions made by this module. It doesn't pass on keys you gave to `boto3.Session` yourself.

## Tests

`uv run pytest` needs `aws` version 2 on your `PATH`. The tests use a fake AWS server on localhost and made-up keys.
