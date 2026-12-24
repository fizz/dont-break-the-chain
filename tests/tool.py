"""A small command-line tool that uses the module the way the README says to."""

import argparse
import subprocess
import sys

import dont_break_the_chain as chain

parser = argparse.ArgumentParser()
chain.add_aws_args(parser)
parser.add_argument("--child", nargs=argparse.REMAINDER, help="run this command as the same identity")
args = parser.parse_args()
session = chain.session_from(args)
if args.child:
    sys.exit(subprocess.run(args.child, check=False, env=chain.session_env(session)).returncode)
print(session.client("sts").get_caller_identity()["Arn"])
