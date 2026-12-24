# dont-break-the-chain

Stop reimplementing the credential chain. Give your Python tool the one `aws` already uses.

Everyone who works in AWS has already done the setup. They have their profiles, SSO, MFA, `aws login`, and a default
Region, and they know what `--profile` and `AWS_PROFILE` mean. Then they run your boto3 script, and it can talk to
a different account from the `aws` command they typed a minute ago.

I'm cranky about tools that rename perfectly good vendor vocabulary, and I kept catching myself writing them, because
the piece I needed didn't exist. This is that piece. Your tool gets `--profile` and `--region`, reads the same
environment variables in the same order as `aws`, and inherits all the config its users have already sweated over.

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

For a one-file script, `uv run --with dont-break-the-chain mytool.py` is enough, as long as the script imports the
module. If you don't use argparse, call `chain.session()` or `chain.session(profile="dev", region="us-west-2")`.

## boto3 and the CLI read your shell differently

Version 2 of the AWS CLI changed the order in which it reads your settings. boto3 kept the old one:

| You set | `aws` uses | boto3 uses |
|---|---|---|
| only `AWS_REGION` | `AWS_REGION` | the config file, as if you had set nothing |
| `AWS_REGION` and `AWS_DEFAULT_REGION` | `AWS_REGION` | `AWS_DEFAULT_REGION` |
| `AWS_PROFILE` and `AWS_DEFAULT_PROFILE` | `AWS_PROFILE` | `AWS_DEFAULT_PROFILE` |

So you check who you are with `aws sts get-caller-identity`, you run your script in the same shell, and the script goes
to work somewhere else. Both of them are doing what they were built to do. AWS
[changed the CLI in 2.0.0](https://github.com/aws/aws-cli/blob/v2/CHANGELOG.rst) and
[won't change boto3 1.x](https://github.com/boto/boto3/issues/2574), because existing scripts depend on the old order.

The tests sign a request in 128 combinations of options and variables. Ordinary boto3 code used a different key or
Region from `aws` in 39 of them. With this module it was none.
[Run them yourself](https://github.com/fizz/dont-break-the-chain/blob/main/tests/test_same_as_the_cli.py): both counts
are tests.

Ben Kehoe wants a `--profile` option on every Python command-line tool, and says why in
[boto3 Sessions, and Why You Should Use Them](https://ben11kehoe.medium.com/boto3-sessions-and-why-you-should-use-them-9b094eb5ca8e).
He's right. This does that, and settles the variables where boto3 and the CLI still disagree.

## The one place I break the chain

I keep a shell function called `aws:clean` that wipes every `AWS_*` variable out of my shell, and I've always hated that
I need it. A leftover `AWS_REGION` beats every profile I name afterwards, and nothing tells me. So
`aws --profile my-govcloud` sends my GovCloud credentials to us-east-1, where AWS refuses them.

That's the one CLI habit I don't copy. When the leftover Region is in a different AWS partition from the profile, it
can't work, so the profile's own Region wins and you hear about it on stderr:

```
profile my-govcloud: using its own Region us-gov-east-1, because its credentials don't work in AWS_REGION=us-east-1
```

It does the same for a profile from `AWS_PROFILE`, unless access keys or a web identity in the environment beat that
profile.

Inside one partition you might mean it, so `AWS_REGION` wins, as it does in the CLI. If you typed `--profile`, you get a
warning:

```
profile dev is set to us-west-2, but AWS_REGION=us-east-1 wins
```

`--region` beats everything. Both messages go through Python's `logging`, under the name `dont_break_the_chain`.

## How it works

There's no credential code in here. I was shocked to learn that botocore lets you change its lookup order, through a
setting called `session_vars`. This module passes in the CLI's order and gets out of the way. SSO, `aws login`, assumed
roles, `credential_process`, and instance roles are still botocore's job.

**`aws login`.** I'm banning long-lived access keys from everything I run, so this had to work. boto3 can use these
sessions from version 1.41, if the `awscrt` package is there, and installing this module installs both. Sign in once,
and `aws` and your tool share the session. When its short-lived keys run out, whichever runs next renews them for both.
A role can use an `aws login` profile as its source, and you don't need a second profile that wraps the CLI in
`credential_process`.

**MFA and assumed roles.** The CLI saves assumed-role sessions in `~/.aws/cli/cache`. This module reads and writes the
same files, so an MFA code you typed for `aws` works here too. In a job without a terminal, the code can come from a
pipe: `oathtool ... | mytool`. If any profile in the role chain sets `credential_cache = memory`, nothing is written to
disk.

**Child commands.** `session_env` sets both names of each pair, because some SDKs read only one. If you chose a profile
by name, it also removes access keys and web identity settings from the child's environment, because those would beat the
profile.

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

`uv run pytest` needs `aws` version 2 on your `PATH`, because the tests compare the module with the real command. The
AWS on the other end is a fake one on localhost, and the keys are made up.

## The name

I'm always telling people to trust the credential chain: don't reinvent it, use it correctly, and it will work. "Don't
break the chain" is the advice Jerry Seinfeld made famous, about doing your work every single day. He didn't invent it
either.
