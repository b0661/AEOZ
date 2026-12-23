% SPDX-License-Identifier: Apache-2.0
(install-page)=

# Installation Guide

This guide provides different methods to install `AEOZ`:

- Installation from Source (GitHub) (M1)
- Installation from Release Package (GitHub) (M2)
- Installation with Docker (DockerHub) (M3)
- Installation with Docker (docker-compose) (M4)
- Installation in Home Assistant (M5)

Choose the method that best suits your needs.

:::{admonition} Tip
:class: Note
If you need to update instead, see the [Update Guideline](update-page). For reverting to a previous
release see the [Revert Guideline](revert-page).
:::

## Installation Prerequisites

Before installing, ensure you have the following:

### For Source / Release Installation (M1/M2)

- Python 3.11+
- uv (recommended)
- Git (only for source)
- Tar/Zip (for release package)

### For Docker Installation (M3/M4)

- Docker Engine 20.10 or higher
- Docker Compose (optional, recommended)

:::{admonition} Tip
:class: Note
See [Install Docker Engine](https://docs.docker.com/engine/install/) on how to install docker on
your Linux distro.
:::

### For Installation in Home Assistant (M5)

- [Home Assistant Operating System](https://www.home-assistant.io/installation/)

:::{admonition} Warning
:class: Warning
`AEOZ` is a [Home Assistant add-on](https://www.home-assistant.io/addons/).
[Home Assistant Container](https://www.home-assistant.io/installation/) installations don’t
have access to add-ons.
:::

## Install uv (one-time setup)

```{eval-rst}
.. tabs::

  .. tab:: Windows

     .. code-block:: powershell

        irm https://astral.sh/uv/install.ps1 | iex

  .. tab:: Linux

     .. code-block:: bash

        curl -LsSf https://astral.sh/uv/install.sh | sh
```

## Installation from Source (GitHub) (M1)

Recommended for developers or users wanting the latest updates.

### 1) Clone the Repository (M1)

```{eval-rst}
.. tabs::

  .. tab:: Windows

     .. code-block:: powershell

        git clone https://github.com/b0661/AEOZ.git
        cd AEOZ

  .. tab:: Linux

     .. code-block:: bash

        git clone https://github.com/b0661/AEOZ.git
        cd AEOZ
```

### 2) Create a Virtual Environment and install dependencies (M1)

```{eval-rst}
.. tabs::

  .. tab:: Windows

     .. code-block:: powershell

        uv sync --extra dev

  .. tab:: Linux

     .. code-block:: bash

        uv sync --extra dev

```

### 3) Run the AEOZ application (M1)

```{eval-rst}
.. tabs::

  .. tab:: Windows

     .. code-block:: powershell

        uv run python -m aeoz.applications.aeoz.main

  .. tab:: Linux

     .. code-block:: bash

        uv run python -m aeoz.applications.aeoz.main

```

The AEOZ application is now available at:

- API: [http://localhost:8603/docs](http://localhost:8603/docs)
- AEOZdash: [http://localhost:8604](http://localhost:8604)

If you want to make the AEOZ application and AEOZdash accessible from outside of your machine or container at
this stage of the installation provide appropriate IP addresses on startup.

<!-- pyml disable line-length -->
```{eval-rst}
.. tabs::

  .. tab:: Windows

     .. code-block:: powershell

        $env:AEOZ_SERVER__AEOZDASH__HOST = "0.0.0.0"
        uv run python -m aeoz.applications.aeoz.main --host 0.0.0.0

  .. tab:: Linux

     .. code-block:: bash

        AEOZ_SERVER__AEOZDASH__HOST=0.0.0.0 uv run python -m aeoz.applications.aeoz.main --host 0.0.0.0

```
<!-- pyml enable line-length -->

### 4) Configure the EOS (M1)

Use AEOZdash at [http://localhost:8604](http://localhost:8604) to configure the `EOS`.

## Installation from Release Package (GitHub) (M2)

This method is recommended for users who want a stable, tested version.

### 1) Download the Latest Release (M2)

Visit the [Releases page](https://github.com/b0661/AEOZ/tags) and download the latest
release package (e.g., `eos-v0.2.0.tar.gz` or `eos-v0.2.0.zip`).

### 2) Extract the Package (M2)

```bash
tar -xzf eos-v0.2.0.tar.gz  # For .tar.gz
# or
unzip eos-v0.2.0.zip  # For .zip

cd eos-v0.2.0
```

### 3) Create a virtual environment, run the AEOZ application and configure EOS (M2)

Follow Step 2), 3) and 4) of method M1. Start at
`2) Create a Virtual Environment and install dependencies`

### 4) Update the source code (M2)

To extract a new release to a new directory just proceed with method M2 step 1) for the new release.

You may remove the old release directory afterwards.

## Installation with Docker (DockerHub) (M3)

This method is recommended for easy deployment and containerized environments.

### 1) Pull the Docker Image (M3)

```bash
docker pull b0661/aeoz:latest
```

`latest` follows the `main` branch, so it is the current development state. For a release,
pull its version tag. Release tags have no leading `v`, e.g. `0.4.0`:

```bash
docker pull b0661/aeoz:<version>
```

### 2) Run the Container (M3)

**Basic run:**

```bash
docker run -d \
  --name aeoz \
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
```

### 3) Verify the Container is Running (M3)

```bash
docker ps
docker logs aeoz
```

The AEOZ application should now be accessible at [http://localhost:8603/docs](http://localhost:8603/docs) and
AEOZdash should be available at [http://localhost:8604](http://localhost:8604).

### 4) Configure the EOS (M3)

Use AEOZdash at [http://localhost:8604](http://localhost:8604) to configure the `EOS`. In the
dashboard, go to:

```bash
Config
```

## Installation with Docker (docker-compose) (M4)

### 1) Get the aeoz source code (M4)

You may use either method M1 or method M2 to get the source code.

### 2) Build and run the container (M4)

```{eval-rst}
.. tabs::

  .. tab:: Windows

     .. code-block:: powershell

        docker compose up --build

  .. tab:: Linux

     .. code-block:: bash

        docker compose up --build

```

### 3) Verify the Container is Running (M4)

```bash
docker ps
docker logs aeoz
```

The AEOZ application should now be accessible at [http://localhost:8603/docs](http://localhost:8603/docs) and
AEOZdash should be available at [http://localhost:8604](http://localhost:8604).

The configuration file is in `${HOME}/.local/share/AEOZ/config/EOS.config.json`.

### 4) Configure EOS (M4)

Use AEOZdash at [http://localhost:8604](http://localhost:8604) to configure the `EOS`. In the
dashboard, go to:

```bash
Config
```

You may edit the configuration file directly at
`${HOME}/.local/share/AEOZ/config/EOS.config.json`.

## Installation in Home Assistant (M5)

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fb0661%2FAEOZ)

### 1) Add the repository URL (M5)

In Home Assistant, go to:

```bash
Settings → Add-ons → Add-on Store → ⋮ (top-right menu) → Repositories
```

and enter the URL of this Git repository:

```bash
https://github.com/b0661/AEOZ
```

### 2) Install the add-on (M5)

After adding the repository, the add-on will appear in the Add-on Store. Click `Install`.

### 3) Start the add-on (M5)

Once installed, click `Start` in the add-on panel.

### 4) Access the dashboard (M5)

Click `Open Web UI` in the add-on panel.

### 5) Configure EOS (M5)

In the dashboard, go to:

```bash
Config
```

### 6) Access AEOZdash through an external reverse proxy (M5)

Home Assistant Ingress needs no further setup. An external reverse proxy needs two
settings, because AEOZdash runs on its own port:

1. Map the optional add-on port `8604` in:

   ```bash
   Settings → Add-ons → AEOZ → Configuration → Network
   ```

   The port is unpublished by default. Route the proxy to it and set
   `server.aeozdash.host` to `0.0.0.0`, so AEOZdash accepts connections from the proxy.

2. Set `server.aeozdash.public_url` to the address the browser uses, for example
   `https://eos.example.com:8604`. The AEOZ application redirects to that address instead of guessing one
   from the request. Without it, the AEOZ application only redirects to hosts it knows, such as
   `localhost` or its own IP address, and answers with an error page otherwise.

## Helpful Docker Commands

### View logs

```bash
docker logs -f aeoz
```

### Stop the container

```bash
docker stop aeoz
```

### Start the container

```bash
docker start aeoz
```

### Remove the container

```bash
docker rm -f aeoz
```

### Update to latest version

```bash
docker pull b0661/aeoz:latest
docker stop aeoz
docker rm aeoz
# Then run the container again with the run command
```

### Solve docker DNS not working

Switch Docker to use the real resolv.conf, not the stub.

1️⃣ Replace /etc/resolv.conf symlink

```bash
sudo ln -sf /run/systemd/resolve/resolv.conf /etc/resolv.conf
```

This file contains the actual upstream DNS servers (e.g. your Fritz!Box).

2️⃣ Restart Docker

```bash
sudo systemctl restart docker
```

3️⃣ Verify

```bash
docker run --rm busybox nslookup registry-1.docker.io
```

You should now see a valid IP address.
