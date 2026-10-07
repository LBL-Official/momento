#!/bin/bash
# Bootstrap for the dedicated NBA RV Theory instance (AL2023 arm64). No credentials here.
set -euxo pipefail
exec > >(tee /var/log/momento-nbarv-bootstrap.log) 2>&1
timedatectl set-timezone UTC
dnf install -y python3.11 python3.11-pip awscli >/dev/null 2>&1 || dnf install -y python3.11 python3.11-pip aws-cli
id momento >/dev/null 2>&1 || useradd --system --home-dir /var/lib/momento --create-home --shell /sbin/nologin momento
mkdir -p /var/lib/momento/nba-rv-theory
chown -R momento:momento /var/lib/momento
systemctl enable --now amazon-ssm-agent || true
echo bootstrap-done
