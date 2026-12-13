# IaC Validator

The IaC Validator project tests the Infrastructure as Code (IaC) files of a
repository - Dockerfiles, Docker Compose files and Kubernetes manifests - in
the same way application code is tested. It runs as a quality gate in a CI/CD
pipeline, so that structural and runtime errors in the infrastructure are
caught before the change is merged. The project is developed as the BYZ695
graduation project of the Hacettepe University Software Engineering program.

[[_TOC_]]

## Overview

The validator is built on pytest. How a target repository is tested is
defined only in a target configuration YAML file under `targets/`; the test
suites are generic and contain no project-specific code. Results of every
layer are reported as pytest results in a JUnit XML report.

### Key Features

1. **Layered validation:** cheap checks run first (static, structural, then
   runtime), so an error is caught in the earliest possible layer.
2. **Cross-file structural rules:** Dockerfile, Compose and Kubernetes models
   are checked for consistency with each other, for example Service
   `targetPort` against `containerPort`.
3. **Project independence:** differences between target projects live only in
   the target configuration.
4. **Pinned targets:** target repositories are cloned at a fixed commit and
   never modified.

The architecture is described in [docs/architecture.md](docs/architecture.md).

## Usage Guide

Some of the variables need to be provided either in the CI/CD variables or
pipeline schedule variables before setting up a pipeline schedule. Tokens must
be added as CI/CD variables, **"Mask Variable"** option checked.

| VARIABLE | DEFAULT | DESCRIPTION | REQUIRED |
|----------|---------|-------------|----------|
| TARGET | | Path of the target configuration YAML file. | X |
| LAYER | all layers | Validation layer to run: `static`, `structural` or `runtime`. | |
| WORK_DIR | `.work` | Directory the target repositories are cloned into. | |
| REPORT_DIR | `reports` | Directory the JUnit XML report is written to. | |
| DRY_RUN | False | Do not clone or check out the target repository. | |
| LOGLEVEL_CMDLINE | INFO | Log level of the console output. | |
| LOGLEVEL | DEBUG | Log level of the log file. | |
| LOGPATH | `log/iac_validator.log` | Path of the log file. | |

Example run of the structural layer against the first target project:

```shell
poetry run iac-validator --target targets/voting-app.yaml --layer structural
```

## Preparation

1. **Repository Checkout:**

    The target repository is cloned into `WORK_DIR` and checked out at the
    commit pinned in the target configuration. An existing clone is reused.

2. **Rendering:**

    Dockerfiles are parsed into build stages, Compose files are resolved with
    `docker compose config` and Kubernetes manifests are read as plain files,
    built with `kubectl kustomize` or rendered with `helm template`.

## Static Validation

1. **Dockerfile Linting:**

    Every configured Dockerfile is linted with hadolint, using the hadolint
    configuration and inline ignores of the target repository. Violations at
    or above `static.hadolint_failure_threshold` fail the test, the others are
    reported as pytest warnings.

2. **Kubernetes Schema Validation:**

    Every Kubernetes source is validated with kubeconform in strict mode;
    Kustomize and Helm sources are rendered first. Schemas are downloaded on
    the first run and cached in `WORK_DIR/kubeconform-cache`.

3. **Compose Validation:**

    The Compose files are validated with `docker compose config --quiet`.

A missing command line tool skips the related test instead of failing it.

| **Setting** | **Default** | **Description** |
|-------------|-------------|-----------------|
| `static.hadolint_failure_threshold` | `error` | Lowest hadolint level that fails the test: `error`, `warning`, `info` or `style`. |
| `static.kubernetes_version` | latest | Kubernetes version the schemas are selected for, for example `1.33.0`. |
| `static.schema_locations` | kubeconform default | Additional schema locations, for example for custom resources. |
| `static.ignore_missing_schemas` | False | Skip resources without a schema instead of failing. |

## Structural Validation

1. **Parsing:**

    Every configured file type must be readable and parseable; a failure is
    reported by the `test_parse` test of that file type.

2. **Rules:**

    Each structural rule is a separate test. Error findings fail the test,
    warning findings are reported as pytest warnings. Rules can be disabled
    per target with `structural.ignore`.

| **Rule** | **Description** |
|----------|-----------------|
| DF-01 | Base images have a fixed tag or digest. |
| DF-02 | The final stage of an image that serves ports declares `EXPOSE`. |
| DF-03 | The final stage does not run as root. |
| DF-04 | The final stage defines a `HEALTHCHECK` (warning). |
| CO-01 | Every `depends_on` entry refers to a defined service. |
| CO-02 | No two services publish the same host port. |
| CO-03 | A `service_healthy` dependency defines a healthcheck. |
| CO-04 | Pulled service images have a fixed tag or digest. |
| K8-01 | Every Service selector matches a workload. |
| K8-02 | Every Service `targetPort` is declared by the selected containers. |
| K8-03 | Every probe port is declared by its container. |
| K8-04 | Container images have a fixed tag or digest. |
| K8-05 | Containers define resource requests and limits (warning). |
| X-01 | Dockerfile, Compose and Kubernetes declare the same ports. |
| X-02 | Host names used by services exist in Compose and Kubernetes. |

| **File Name** | **Description** |
|---------------|-----------------|
| `reports/<target>-junit.xml` | JUnit XML report with one test case per rule, Dockerfile or Kubernetes source and the findings as properties. |
| `log/iac_validator.log` | Log file of the run. |

## Runtime Validation

1. **Start:** The Compose services are built and started with
    `docker compose up --wait` under the project name `iacval-<target>`.
2. **Checks:** RT-01 containers are running and healthy, RT-02 expected
    ports accept connections, RT-03 HTTP endpoints return the expected status,
    RT-04 services can connect to their dependencies. Checks run in a probe
    container that shares the network of the service container.
3. **Cleanup:** The project is removed with `docker compose down --volumes`
    whatever the result is.

The Kubernetes manifests are validated in a temporary kind cluster:

1. **Start:** A kind cluster `iacval-<target>-<random>` is created with its
    own kubeconfig file in the work directory. Images listed in
    `runtime.kubernetes.builds` are built from the pinned commit; local images
    are loaded with `kind load image-archive`; the manifests are applied.
2. **Checks:** RK-01 workloads are rolled out, RK-02 Services have ready
    endpoints, RK-03 expected Services forward to the container port and
    accept connections, RK-04 HTTP endpoints return the expected status
    through the Service, RK-05 source pods can connect to their dependencies.
    Checks run in ephemeral probe containers added with `kubectl debug`.
3. **Cleanup:** The cluster and its kubeconfig file are deleted whatever the
    result is.

| **Setting** | **Default** | **Description** |
|-------------|-------------|-----------------|
| `runtime.wait_timeout_in_sec` | 300 | Time the services may take to become healthy. |
| `runtime.probe_image` | `busybox:1.37.0@sha256:…` | Image of the probe container. |
| `runtime.base_image_overrides` | | Base images replaced at build time, for example with a registry mirror. |
| `runtime.kubernetes.node_image` | `kindest/node:v1.37.0@sha256:…` | Node image of the temporary kind cluster. |
| `runtime.kubernetes.builds` | | Images of the manifests built from the repository (`{context, dockerfile}`) and loaded into the cluster instead of being pulled. |

## Further Information

[Developer documentation](docs/developer.md) can be used to navigate your path
as a developer and when configuring VSCode.
