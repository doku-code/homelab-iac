# The CI job image of every ci-base runner label (configure-ci-runner.yml, ci_runner_ci_base_image, by digest).
# Built and pushed only by .forgejo/workflows/publish-ci-base.yml under a new version (TASK-113, audit A2-03): the base
# by digest, every download checked against a committed sha256, no installer script.
FROM docker.io/library/node:22.23.5-bookworm@sha256:452a97b71465cc1dfb61eddf8e5f3b6f156bab7de21f37d25d8a61eaccc24844

# Equal to validate.yml's GITLEAKS_VERSION / GITLEAKS_SHA256 (tests/ci-runner.py).
ARG GITLEAKS_VERSION=8.30.1
ARG GITLEAKS_SHA256=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb

# Debian packages come from the base's signed archive. python3 and python3-venv: the SDK workflows' interpreter
# (Debian 12: 3.11), so no job installs one at run time.
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash git git-lfs curl ca-certificates jq openssh-client gnupg tar python3 python3-venv && \
    rm -rf /var/lib/apt/lists/*

RUN test "$(dpkg --print-architecture)" = amd64 && \
    curl -fsSL "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz" \
      -o /tmp/gitleaks.tar.gz && \
    printf '%s  %s\n' "$GITLEAKS_SHA256" /tmp/gitleaks.tar.gz | sha256sum --check --strict && \
    tar -xzf /tmp/gitleaks.tar.gz -C /usr/local/bin gitleaks && \
    chmod 0755 /usr/local/bin/gitleaks && rm /tmp/gitleaks.tar.gz

RUN bash --version && git --version && git-lfs --version && curl --version && \
    jq --version && ssh -V && node --version && python3 --version && python3 -m venv --help >/dev/null && \
    test "$(gitleaks version)" = "$GITLEAKS_VERSION"
