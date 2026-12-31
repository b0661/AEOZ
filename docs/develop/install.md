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

### CPU requirements on amd64/x86-64 (M1-M5)

On amd64/x86-64 the NumPy version of AEOZ needs a CPU with **x86-64-v2**; in a virtual machine
the virtual CPU model must expose it. ARM64 is not affected. See
[NumPy X86_V2 startup error](#numpy-x86_v2-startup-error).

### For Source / Release Installation (M1/M2)

- Python 3.13.5 or later. Debian 13's system Python meets this requirement. To install the latest
  Python 3.13 release with uv, run `uv python install 3.13`.
- uv (recommended)
- Git (only for source)
- Tar/Zip (for release package)

To use Debian's system Python with the uv commands below, run
`export UV_PYTHON=/usr/bin/python3` in the same shell before installing or starting EOS. The export
only lasts for that shell. If you start EOS with `uv run` from a new shell, a service, or a
scheduled job, set `UV_PYTHON` there as well, for example `Environment=UV_PYTHON=/usr/bin/python3`
in the systemd service unit. A service that starts the virtual environment's Python directly, for
example `ExecStart=/path/to/EOS/.venv/bin/python -m aeoz.applications.aeoz.main`, does not need it.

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
docker pull b0661/aeoz:0.4.1
```

`latest` follows stable releases. Use `main` for development builds. Until the first stable release
after 0.4.1, `latest` still points to an older development build. For a new installation, use
`0.4.1` during this transition. To pin any release, omit the leading `v` from its tag.

```bash
docker pull b0661/aeoz:<version>
```

### 2) Run the Container (M3)

**Basic run:**

```bash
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
  b0661/aeoz:0.4.1
```

`-v aeoz-data:/data` keeps the configuration and the measurements in the named volume `aeoz-data`.
Without it, Docker creates a new, empty volume for every new container, and an update loses all
data. If your container runs without it, see [Updating Docker Installation (M3)](update-page) before
you remove it.

For discovery of the AEOZ application via mDNS on Linux, use `--network host` instead of the port
mappings, see [Docker with the host network](#network-discovery-docker-host).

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

        docker compose build
        .\docker-compose.ps1

  .. tab:: Linux

     .. code-block:: bash

        docker compose up --build

```

On Windows, `docker-compose.ps1` sets the data directory of the host and starts the container in the
background.

`docker-compose.yaml` runs the AEOZ application in a bridge network with port mapping. For
discovery of the AEOZ application via mDNS on Linux, add the host network override
`docker-compose.host.yaml`, see [Docker with the host network](#network-discovery-docker-host).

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

If browsers use a different address for the API, set the
[public API link](../eos/serverapi.md#public-api-link-in-aeozdash) in AEOZdash.

## NumPy X86_V2 startup error

If the add-on or container repeatedly exits before the AEOZ application starts, look for this error in its log:

```text
RuntimeError: NumPy was built with baseline optimizations:
(X86_V2) but your machine doesn't support:
(X86_V2).
```

The traceback may start with `import pandas`, but the failure occurs while pandas imports NumPy.
It means the installed NumPy binary cannot run on the CPU features visible to that process.
The EOS configuration, Home Assistant credentials and energy settings cannot resolve this import error.
On a CPU without SSE4.1, NumPy may instead exit with an `Illegal instruction` error before it can
show a Python traceback or the AEOZ startup guidance.

NumPy raised its default x86 CPU baseline to x86-64-v2 in
[NumPy 2.4](https://numpy.org/doc/2.4/release/2.4.0-notes.html#modulate-dispatched-x86-cpu-features).
See also [Akkudoktor-EOS issue #901](https://github.com/Akkudoktor-EOS/EOS/issues/901), where changing the
virtual CPU model resolved the same startup failure.

### Home Assistant or Docker in a virtual machine

1. Check both the physical host's CPU capabilities and the CPU model assigned to the VM.
   A modern host can still present a legacy CPU model to the guest.
2. Back up the VM and record its current CPU settings. Shut the VM down before changing its
   virtual CPU model.
3. Configure the hypervisor to expose x86-64-v2 features to the guest. For example, in Proxmox,
   select a supported `x86-64-v2` CPU model, or `host` passthrough when appropriate.
   Choose a model compatible with all intended hosts if the VM may migrate between them.
   The physical CPU must support the selected model; passthrough cannot add missing instructions.
4. Start the VM again, then start the AEOZ application and check its log. The NumPy import error should disappear
   if the required features are now exposed. Check any remaining startup errors separately.

Changing only the AEOZ add-on configuration, reinstalling the same image or restarting the
container with the same virtual CPU model does not expose additional CPU features.

### Physical CPU without x86-64-v2 support

The current amd64 binary dependencies require a compatible CPU. Run AEOZ on supported hardware
instead; changing the hypervisor's advertised CPU model does not make an older physical CPU
execute instructions it lacks. Downgrading individual NumPy/pandas dependencies is not the
supported fix and can violate the project's locked dependency set.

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
docker pull b0661/aeoz:0.4.1
docker stop -t 60 aeoz
docker rm aeoz
# Then run the container again with the run command, with the same volume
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
