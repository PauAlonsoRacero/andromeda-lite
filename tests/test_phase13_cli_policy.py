"""Fase 13 · H4: motor de política CLI (sin ejecución). Regresiones de bypass típicos."""
import pytest

from app.mcp import cli_policy as cp

P = cp.load_profile("aws")


def d(cmd, sandbox=True):
    return cp.decide(cmd, P, sandbox=sandbox)[0]


def test_profile_loads():
    assert P and P["binary"] == "aws"


def test_disabled_without_sandbox():
    assert d("aws sts get-caller-identity", sandbox=False) == "disabled"


@pytest.mark.parametrize("cmd", ["aws sts get-caller-identity", "aws ec2 describe-instances --region eu-west-1", "aws s3 ls", "aws iam list-users"])
def test_read_only_allowed(cmd):
    assert d(cmd) == "allow"


@pytest.mark.parametrize("cmd", ["aws s3 rm s3://x/y", "aws iam create-user --user-name a", "aws ec2 terminate-instances --instance-ids i-1",
                                 "aws configure", "aws sts get-caller-identity --profile admin", "aws s3 ls --endpoint-url=http://evil"])
def test_destructive_or_redirecting_denied(cmd):
    assert d(cmd) == "deny"


@pytest.mark.parametrize("cmd", ["aws sts get-caller-identity; rm -rf /", "aws s3 ls | sh", "aws s3 ls $(id)", "aws s3 ls `id`",
                                 "aws s3 ls > /etc/x", "aws s3 ls && aws s3 rm s3://x", "", "ls -la", "curl http://x"])
def test_shell_injection_and_other_binaries_denied(cmd):
    assert d(cmd) == "deny"


def test_deny_beats_allow_and_global_flag_cannot_hide_subcommand():
    assert d("aws --region eu-west-1 s3 rm s3://b") == "deny"          # el flag global delante no oculta el subcomando


def test_unknown_goes_to_ask():
    assert d("aws lambda list-functions") == "ask"


def test_env_scrubbed():
    env = {"PATH": "/bin", "AWS_SECRET_ACCESS_KEY": "x", "AWS_SESSION_TOKEN": "y", "AWS_REGION": "eu-west-1", "HOME": "/root"}
    assert cp.scrub_env(env, P) == {"PATH": "/bin", "AWS_REGION": "eu-west-1"}


def test_no_profile_denies():
    assert cp.decide("aws s3 ls", None, sandbox=True)[0] == "deny"


# ── Fase 14.2: argumentos con esquema (file://, fileb://) nunca pasan a ALLOW automático ──
def _aws():
    return cp.load_profile("aws")


def test_aws_file_scheme_goes_to_ask():
    d, _ = cp.decide("aws ec2 describe-instances --cli-input-json file:///etc/passwd", _aws(), sandbox=True)
    assert d == "ask"
    d, _ = cp.decide("aws s3api list-buckets --cli-input-json=fileb:///Users/x/.ssh/id_rsa", _aws(), sandbox=True)
    assert d == "ask"


def test_aws_plain_allow_still_works_and_deny_still_wins():
    assert cp.decide("aws sts get-caller-identity", _aws(), sandbox=True)[0] == "allow"
    assert cp.decide("aws s3 rm s3://b/k --cli-input-json file:///x", _aws(), sandbox=True)[0] == "deny"
