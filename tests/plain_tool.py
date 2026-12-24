"""The same small tool in ordinary boto3, without the module."""

import argparse

import boto3

parser = argparse.ArgumentParser()
parser.add_argument("--profile")
parser.add_argument("--region")
args = parser.parse_args()
session = boto3.Session(profile_name=args.profile, region_name=args.region)
print(session.client("sts").get_caller_identity()["Arn"])
