% SPDX-License-Identifier: Apache-2.0
(getting-started-page)=

# Getting Started

## Installation and Running

`AEOZ` can be installed and run using several different methods:

- **Release package** (for stable versions)
- **Docker image** (for easy deployment)
- **From source** (for developers)

See the [installation guideline](#install-page) for detailed instructions on each method.

### Where to Find AEOZ

- **Release Packages**: [GitHub Releases](https://github.com/b0661/AEOZ/releases)
- **Docker Images**: [Docker Hub](https://hub.docker.com/r/b0661/aeoz)
- **Source Code**: [GitHub Repository](https://github.com/b0661/AEOZ)

## Configuration

The Energy Optimization System (EOS) provided by `AEOZ` uses the `EOS.config.json` file to manage
all configuration settings.

### Default Configuration

If essential configuration settings are missing, the application automatically uses a default
configuration to get you started quickly.

### Custom Configuration Directory

You can specify a custom location for your configuration by setting the `AEOZ_DIR` environment
variable:

```bash
export AEOZ_DIR=/path/to/your/config
```

**How it works:**

- **If `EOS.config.json` exists** in the `AEOZ_DIR` directory → the application uses this
  configuration
- **If `EOS.config.json` doesn't exist** → the application creates a default `EOS.config.json`

### Creating Your Configuration

There are three ways to configure the `EOS`:

1. **AEOZdash (Recommended)** - The easiest method is to use the web-based dashboard at
   [http://localhost:8604](http://localhost:8604). Its [setup assistant](#setup-page) takes you
   through the first configuration step by step.

2. **Manual editing** - Create or edit the `EOS.config.json` file directly in your preferred text
   editor

3. **Server API** - Programmatically change configuration through the [server API](#server-api-page)

For a complete reference of all available configuration options, see the
[configuration guideline](#configuration-page).

## Quick Start Example

Use `0.4.1` for a new installation until the next stable release updates `latest`.

```bash
# Pull the latest docker image
docker pull b0661/aeoz:latest

# Run the application
docker run -d \
  --name aeoz \
  --restart unless-stopped \
  --stop-timeout 60 \
  -v aeoz-data:/data \
  -p 8603:8603 \
  -p 8604:8604 \
  -e OPENBLAS_NUM_THREADS=1 \
  -e OMP_NUM_THREADS=1 \
  -e MKL_NUM_THREADS=1 \
  -e AEOZ_SERVER__AEOZ__HOST=0.0.0.0 \
  -e AEOZ_SERVER__AEOZ__PORT=8603 \
  -e AEOZ_SERVER__AEOZDASH__HOST=0.0.0.0 \
  -e AEOZ_SERVER__AEOZDASH__PORT=8604 \
  --ulimit nproc=65535:65535 \
  --ulimit nofile=65535:65535 \
  --security-opt seccomp=unconfined \
  b0661/aeoz:latest

# Access the dashboard
open http://localhost:8604
```
