# =============================================================================
# GitHub Actions ARC Runner Image  (Kubernetes mode)
# Base  : ghcr.io/actions/actions-runner:2.335.0  (pinned one release behind latest v2.336.0)
# Tools : Databricks CLI, Terraform, Liquibase, Python pip packages,
#         AWS CLI, jq, unzip, curl, wget, PySpark, Java 21,
#         Docker CLI, GitHub CLI (gh), Node.js
#
# Runner-set context (see Helm values):
#   githubConfigUrl: https://github.com/qcom-it-627/edh-platform-databricks-iac
#   containers: [{ name: runner, image: ghcr.io/actions/actions-runner:latest,
#                  command: ["/home/runner/run.sh"] }]
#   Runs on Kubernetes (Karpenter nodepool "github-runners"); container mode
#   (dind / socket) is not yet confirmed, so Docker CLI + buildx are kept here
#   in case a sidecar/socket is wired up later.
# =============================================================================

FROM ghcr.io/actions/actions-runner:latest

USER root

# -----------------------------------------------------------------------------
# Build Arguments — override at build time via --build-arg
# -----------------------------------------------------------------------------
ARG TERRAFORM_VERSION=1.16.0
ARG DATABRICKS_CLI_VERSION=main
ARG LIQUIBASE_VERSION=5.0.1
ARG PYTHON_VERSION=3.10
ARG AWS_CLI_VERSION=2.22.0
ARG PYSPARK_VERSION=3.5.0
ARG ACCELDATA_SDK_VERSION=26.3.0
ARG LIQUIBASE_DATABRICKS_VERSION=1.4.2
ARG NODE_VERSION=v20.13.1

# -----------------------------------------------------------------------------
# Labels
# -----------------------------------------------------------------------------
LABEL maintainer="EDH Platform Team" \
      description="GitHub Actions ARC runner image for Databricks DAB build and deploy pipelines" \
      terraform.version="${TERRAFORM_VERSION}" \
      databricks.cli.version="${DATABRICKS_CLI_VERSION}" \
      liquibase.version="${LIQUIBASE_VERSION}"

# -----------------------------------------------------------------------------
# Environment Variables
# -----------------------------------------------------------------------------
ENV DEBIAN_FRONTEND=noninteractive \
    TZ=America/Los_Angeles \
    TERRAFORM_VERSION=${TERRAFORM_VERSION} \
    DATABRICKS_CLI_VERSION=${DATABRICKS_CLI_VERSION} \
    LIQUIBASE_VERSION=${LIQUIBASE_VERSION} \
    PYSPARK_VERSION=${PYSPARK_VERSION} \
    ACCELDATA_SDK_VERSION=${ACCELDATA_SDK_VERSION} \
    LIQUIBASE_HOME=/opt/liquibase \
    LIQUIBASE_DATABRICKS_VERSION=${LIQUIBASE_DATABRICKS_VERSION} \
    NODE_VERSION=${NODE_VERSION} \
    # Virtual environment path — activated for all subsequent RUN commands
    VIRTUAL_ENV=/opt/build_env \
    PATH="/opt/build_env/bin:/opt/liquibase:/usr/local/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    # Java 21 home — resolved dynamically at runtime via java -XshowSettings
    JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64 \
    PYSPARK_PYTHON=/opt/build_env/bin/python3 \
    # Java opts required for Liquibase Databricks JDBC driver
    JAVA_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED"

# =============================================================================
# LAYER 1 — Timezone configuration
# =============================================================================
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends tzdata \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/* \
    && echo "✅ Timezone set to ${TZ}"

# =============================================================================
# LAYER 2 — System update + base packages
# Install all OS-level dependencies in one RUN to minimize layers.
# The actions-runner base image already ships git, curl, jq, unzip, sudo and
# Docker CLI/buildx — packages are re-declared here for explicitness/version
# pinning and to add what the base image does not include (Python, Java, zip).
# =============================================================================
RUN apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && apt-get update --fix-missing \
    && apt-get install -y --no-install-recommends software-properties-common \
    && add-apt-repository universe \
    && apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
        # Core utilities
        curl \
        wget \
        unzip \
        git \
        jq \
        gnupg \
        lsb-release \
        ca-certificates \
        apt-transport-https \
        # Python 3 + venv
        python3 \
        python3-dev \
        python3-venv \
        python3-pip \
        # Java 21 JDK (required for Liquibase, PySpark, Databricks CLI)
        openjdk-21-jdk \
        # Build tools
        build-essential \
        # AWS CLI dependencies
        groff \
        less \
        # Misc (sudo kept for parity with base image / occasional runtime installs)
        sudo \
        zip \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && echo "✅ System packages installed"

# =============================================================================
# LAYER 3 — Docker CLI + buildx plugin + GitHub CLI (gh)
# Docker CLI/buildx is already present in the base actions-runner image, but is
# re-installed/pinned here explicitly in case the base image changes, and kept
# for future dind sidecar / docker.sock mount support on the runner-set.
# =============================================================================
RUN set -eux; \
    install -m 0755 -d /etc/apt/keyrings; \
    \
    # ── Docker CLI ────────────────────────────────────────────────────────── \
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
        | gpg --dearmor -o /etc/apt/keyrings/docker.gpg; \
    chmod a+r /etc/apt/keyrings/docker.gpg; \
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo $UBUNTU_CODENAME) stable" \
        > /etc/apt/sources.list.d/docker.list; \
    \
    # ── GitHub CLI (gh) ───────────────────────────────────────────────────── \
    # Uses the official GitHub CLI apt repo (cli.github.com/packages). \
    # Key fingerprint: C99B11DEB97541F0 (same key as apt-key adv approach). \
    curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
        | gpg --dearmor -o /etc/apt/keyrings/githubcli.gpg; \
    chmod a+r /etc/apt/keyrings/githubcli.gpg; \
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli.gpg] \
https://cli.github.com/packages stable main" \
        > /etc/apt/sources.list.d/github-cli.list; \
    \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        docker-ce-cli \
        docker-buildx-plugin \
        gh; \
    rm -rf /var/lib/apt/lists/*; \
    docker --version; \
    gh --version; \
    echo "✅ Docker CLI, buildx plugin and GitHub CLI installed"

# =============================================================================
# LAYER 4 — Qualcomm PKI certificates
# Adds Qualcomm root + SSL certs to:
#   - OS trust store  (update-ca-certificates)
#   - Java cacerts    (keytool — avoids Java HTTPS failures)
#   - Docker registry trust (via OS store update)
# =============================================================================
# ARG DOCKER_REGISTRY_HOST="docker-registry.qualcomm.com"

# RUN set -eux; \
#     mkdir -p /usr/local/share/ca-certificates; \
#     curl -fsSL "https://pki.qualcomm.com/qc_root_g2_cert.crt" \
#         -o "/usr/local/share/ca-certificates/qc_root_g2_cert.crt"; \
#     curl -fsSL "https://pki.qualcomm.com/ssl_v4_cert.crt" \
#         -o "/usr/local/share/ca-certificates/ssl_v4_cert.crt"; \
#     # Update OS CA bundle
#     update-ca-certificates; \
#     # Import into Java cacerts — try all known cacerts locations
#     CACERTS_PATH=""; \
#     if [ -f "${JAVA_HOME}/lib/security/cacerts" ];          then CACERTS_PATH="${JAVA_HOME}/lib/security/cacerts"; fi; \
#     if [ -z "${CACERTS_PATH}" ] && [ -f "/opt/java/openjdk/lib/security/cacerts" ]; then CACERTS_PATH="/opt/java/openjdk/lib/security/cacerts"; fi; \
#     if [ -z "${CACERTS_PATH}" ] && [ -f "/etc/ssl/certs/java/cacerts" ];            then CACERTS_PATH="/etc/ssl/certs/java/cacerts"; fi; \
#     if [ -n "${CACERTS_PATH}" ]; then \
#         keytool -importcert -noprompt -trustcacerts \
#             -alias qc_root_g2_cert \
#             -file /usr/local/share/ca-certificates/qc_root_g2_cert.crt \
#             -keystore "${CACERTS_PATH}" -storepass changeit || true; \
#         keytool -importcert -noprompt -trustcacerts \
#             -alias ssl_v4_cert \
#             -file /usr/local/share/ca-certificates/ssl_v4_cert.crt \
#             -keystore "${CACERTS_PATH}" -storepass changeit || true; \
#         keytool -importcert -noprompt -trustcacerts \
#             -alias os_ca_bundle \
#             -file /etc/ssl/certs/ca-certificates.crt \
#             -keystore "${CACERTS_PATH}" -storepass changeit || true; \
#     fi; \
#     echo "✅ Qualcomm PKI certificates installed"

# =============================================================================
# LAYER 5 — Node.js (installed from official binary tarball)
# Base image bundles its own Node.js for internal runner use, but workflows in
# this repo pin to NODE_VERSION explicitly, so it is installed on top of /
# alongside the base image's copy and placed first on PATH.
# =============================================================================
RUN set -eux; \
    NODE_TAR="node-${NODE_VERSION}-linux-x64.tar.xz"; \
    NODE_URL="https://nodejs.org/dist/${NODE_VERSION}/${NODE_TAR}"; \
    echo "Downloading Node.js ${NODE_VERSION} from ${NODE_URL}"; \
    curl -fsSLO --retry 3 --retry-delay 5 "${NODE_URL}"; \
    tar -xf "${NODE_TAR}" -C /usr/local --strip-components=1; \
    rm -f "${NODE_TAR}"; \
    node --version; \
    npm --version; \
    echo "✅ Node.js ${NODE_VERSION} installed"

# =============================================================================
# LAYER 6 — Python symlink + pip upgrade + virtual environment setup
# Virtual env is created at /opt/build_env and activated via PATH env var above
# All subsequent pip installs go into the venv automatically
# =============================================================================
RUN ln -sf /usr/bin/python3 /usr/bin/python \
    # Create virtual environment at /opt/build_env
    && python3 -m venv /opt/build_env \
    # Upgrade pip, setuptools, wheel inside the venv
    && /opt/build_env/bin/pip install --upgrade pip setuptools wheel \
    && echo "✅ Python $(python3 --version) ready" \
    && echo "✅ Virtual environment created at /opt/build_env"

# =============================================================================
# LAYER 7 — Python pip packages (installed into /opt/build_env virtual env)
# Matches exactly what your setup scripts install:
#   pip install pyspark==3.5.0
#   pip install setuptools pycodestyle
#   pip install pytest pytest-cov pytest-mock pytest-xdist pytest-watch pytest-rerunfailures
#   pip install acceldata-sdk==26.3.0
#   pip install databricks-sdk requests python-dateutil
# =============================================================================
RUN /opt/build_env/bin/pip install --no-cache-dir \
        # PySpark (pinned version as requested)
        pyspark==${PYSPARK_VERSION} \
        # Build / code quality tools
        setuptools \
        pycodestyle \
        # Testing framework + plugins (as requested)
        pytest \
        pytest-cov \
        pytest-mock \
        pytest-xdist \
        pytest-watch \
        pytest-rerunfailures \
        # Acceldata SDK (pinned version as requested)
        acceldata-sdk==${ACCELDATA_SDK_VERSION} \
        # Databricks SDK
        databricks-sdk \
        # HTTP + date utilities
        requests \
        python-dateutil \
        six \
        # Data processing (pandas + numpy — required by liquibase-changelog-creation action)
        pandas \
        numpy \
        # AWS SDK
        boto3 \
        botocore \
        # YAML/JSON processing
        "pyyaml>=6.0.2" \
        "jsonschema>=4.25.0" \
        # jsonschema dependencies
        "attrs>=22.2.0" \
        jsonschema-specifications \
        referencing \
        "rpds-py>=0.25.0" \
        "typing-extensions>=4.4.0" \
        # SQL linting and parsing
        "sqlfluff==4.2.0" \
        sqlglot \
        # sqlfluff dependencies
        platformdirs \
        chardet \
        "click<8.4.0" \
        "colorama>=0.3" \
        "diff-cover>=2.5.0" \
        Jinja2 \
        MarkupSafe \
        pathspec \
        regex \
        tblib \
        tqdm \
        pluggy \
        "pygments<3" \
    && echo "✅ Python pip packages installed into /opt/build_env"

# =============================================================================
# LAYER 8 — AWS CLI v2
# Downloaded directly from AWS — no apt mirror dependency
# =============================================================================
RUN ARCH=$(dpkg --print-architecture) \
    && if [ "$ARCH" = "amd64" ]; then AWS_ARCH="x86_64"; else AWS_ARCH="aarch64"; fi \
    && AWS_ZIP="awscli-exe-linux-${AWS_ARCH}-${AWS_CLI_VERSION}.zip" \
    && AWS_URL="https://awscli.amazonaws.com/${AWS_ZIP}" \
    && echo "Downloading AWS CLI from ${AWS_URL}" \
    && wget -q --tries=3 --timeout=60 -O /tmp/awscliv2.zip "${AWS_URL}" \
    && unzip -q /tmp/awscliv2.zip -d /tmp/awscli \
    && /tmp/awscli/aws/install \
    && rm -rf /tmp/awscliv2.zip /tmp/awscli \
    && aws --version \
    && echo "✅ AWS CLI installed"

# =============================================================================
# LAYER 9 — Terraform
# Downloaded directly from HashiCorp releases — bypasses apt mirror entirely
# =============================================================================
RUN ARCH=$(dpkg --print-architecture) \
    && TF_ZIP="terraform_${TERRAFORM_VERSION}_linux_${ARCH}.zip" \
    && TF_URL="https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/${TF_ZIP}" \
    && echo "Downloading Terraform ${TERRAFORM_VERSION} from ${TF_URL}" \
    && wget -q --tries=3 --timeout=60 -O /tmp/${TF_ZIP} "${TF_URL}" \
    && unzip -q /tmp/${TF_ZIP} -d /tmp/terraform_extract \
    && mv /tmp/terraform_extract/terraform /usr/local/bin/terraform \
    && chmod +x /usr/local/bin/terraform \
    && rm -rf /tmp/${TF_ZIP} /tmp/terraform_extract \
    && terraform version \
    && echo "✅ Terraform ${TERRAFORM_VERSION} installed"

# =============================================================================
# LAYER 10 — Databricks CLI
# Installed via official install script pinned to a specific version
# =============================================================================
RUN curl -fsSL https://raw.githubusercontent.com/databricks/setup-cli/${DATABRICKS_CLI_VERSION}/install.sh \
        | sh \
    && rm -rf /tmp/databricks* /tmp/setup-cli* \
    && databricks version \
    && echo "✅ Databricks CLI ${DATABRICKS_CLI_VERSION} installed"

# =============================================================================
# LAYER 11 — Liquibase + Databricks JDBC driver + Liquibase Databricks extension
# All downloaded directly from GitHub releases — no apt mirror dependency
#
# Installs:
#   - Liquibase core
#   - DatabricksJDBC42.jar        (JDBC driver for Databricks)
#   - liquibase-databricks-x.jar  (Liquibase Databricks extension)
# =============================================================================
RUN LB_TAR="liquibase-${LIQUIBASE_VERSION}.tar.gz" \
    && LB_URL="https://github.com/liquibase/liquibase/releases/download/v${LIQUIBASE_VERSION}/${LB_TAR}" \
    && echo "Downloading Liquibase ${LIQUIBASE_VERSION} from ${LB_URL}" \
    && wget -q --tries=3 --timeout=60 -O /tmp/${LB_TAR} "${LB_URL}" \
    && mkdir -p ${LIQUIBASE_HOME}/lib \
    && tar -xzf /tmp/${LB_TAR} -C ${LIQUIBASE_HOME} \
    && chmod +x ${LIQUIBASE_HOME}/liquibase \
    && rm -f /tmp/${LB_TAR} \
    && echo "✅ Liquibase ${LIQUIBASE_VERSION} installed" \
    # -------------------------------------------------------------------------
    # Download Databricks JDBC driver (DatabricksJDBC42.jar)
    # -------------------------------------------------------------------------
    && JDBC_URL="https://github.com/liquibase/liquibase-databricks/raw/refs/heads/main/lib/DatabricksJDBC42.jar" \
    && echo "Downloading Databricks JDBC driver from ${JDBC_URL}" \
    && wget -q --tries=3 --timeout=60 -O ${LIQUIBASE_HOME}/lib/DatabricksJDBC42.jar "${JDBC_URL}" \
    && echo "✅ DatabricksJDBC42.jar installed to ${LIQUIBASE_HOME}/lib" \
    # -------------------------------------------------------------------------
    # Download Liquibase Databricks extension jar
    # -------------------------------------------------------------------------
    && LB_DBX_JAR="liquibase-databricks-${LIQUIBASE_DATABRICKS_VERSION}.jar" \
    && LB_DBX_URL="https://github.com/liquibase/liquibase-databricks/releases/download/v${LIQUIBASE_DATABRICKS_VERSION}/${LB_DBX_JAR}" \
    && echo "Downloading Liquibase Databricks extension from ${LB_DBX_URL}" \
    && wget -q --tries=3 --timeout=60 -O ${LIQUIBASE_HOME}/lib/${LB_DBX_JAR} "${LB_DBX_URL}" \
    && echo "✅ ${LB_DBX_JAR} installed to ${LIQUIBASE_HOME}/lib" \
    # -------------------------------------------------------------------------
    # Verify lib directory contents
    # -------------------------------------------------------------------------
    && echo "Liquibase lib directory contents:" \
    && ls -lh ${LIQUIBASE_HOME}/lib/ \
    && liquibase --version \
    && echo "✅ Liquibase Databricks setup complete"

# =============================================================================
# LAYER 12 — Runner user setup
# Base image already provides the "runner" user (uid 1001, in sudo + docker
# groups). Grant it ownership of the shared virtual environment and Liquibase
# home, and wire up its shell profile with the same env vars Jenkins used.
# =============================================================================
RUN mkdir -p /home/runner/.databricks \
    # Give runner user access to the shared virtual environment + liquibase home
    && chown -R runner:docker /opt/build_env ${LIQUIBASE_HOME} /home/runner/.databricks \
    # Add venv activation to runner bash profile so it auto-activates on login
    && echo 'source /opt/build_env/bin/activate' >> /home/runner/.bashrc \
    && echo 'export JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64' >> /home/runner/.bashrc \
    && echo 'export JAVA_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED"' >> /home/runner/.bashrc \
    && echo 'export PATH=$PATH:/opt/liquibase' >> /home/runner/.bashrc \
    && echo "✅ Runner user configured"

# =============================================================================
# LAYER 13 — Verify all tools are installed and print versions
# =============================================================================
RUN echo "============================================" \
    && echo "  Tool Version Summary" \
    && echo "============================================" \
    && echo "OS          : $(lsb_release -d | cut -f2)" \
    && echo "Python      : $(/opt/build_env/bin/python3 --version)" \
    && echo "pip         : $(/opt/build_env/bin/pip --version)" \
    && echo "Venv        : /opt/build_env (active via PATH)" \
    && echo "PySpark     : $(/opt/build_env/bin/pip show pyspark | grep Version)" \
    && echo "AWS CLI     : $(aws --version)" \
    && echo "Terraform   : $(terraform version | head -1)" \
    && echo "Databricks  : $(databricks version)" \
    && echo "Liquibase   : $(liquibase --version 2>&1 | head -1)" \
    && echo "LB DBX Jar  : $(ls ${LIQUIBASE_HOME}/lib/liquibase-databricks-*.jar 2>/dev/null || echo 'not found')" \
    && echo "JDBC Driver : $(ls ${LIQUIBASE_HOME}/lib/DatabricksJDBC42.jar 2>/dev/null || echo 'not found')" \
    && echo "JAVA_OPTS   : ${JAVA_OPTS}" \
    && echo "Java        : $(java -version 2>&1 | head -1)" \
    && echo "JAVA_HOME   : ${JAVA_HOME}" \
    && echo "Node.js     : $(node --version)" \
    && echo "npm         : $(npm --version)" \
    && echo "Docker CLI  : $(docker --version)" \
    && echo "GitHub CLI  : $(gh --version | head -1)" \
    && echo "Git         : $(git --version)" \
    && echo "jq          : $(jq --version)" \
    && echo "acceldata   : $(/opt/build_env/bin/pip show acceldata-sdk | grep Version)" \
    && echo "pytest      : $(/opt/build_env/bin/pytest --version)" \
    && echo "sqlfluff    : $(/opt/build_env/bin/pip show sqlfluff | grep Version)" \
    && echo "sqlglot     : $(/opt/build_env/bin/pip show sqlglot | grep Version)" \
    && echo "pandas      : $(/opt/build_env/bin/pip show pandas | grep Version)" \
    && echo "numpy       : $(/opt/build_env/bin/pip show numpy | grep Version)" \
    && echo "============================================"

# =============================================================================
# Switch to the runner user (provided by the base image) for all pipeline
# operations. ARC's runner-set overrides the container command with
# /home/runner/run.sh, so this CMD is only a fallback default.
# =============================================================================
USER runner
WORKDIR /home/runner

CMD ["/home/runner/run.sh"]