![AEOZ](./docs/_static/logo-tight.png#gh-light-mode-only)
![AEOZ](./docs/_static/logo-dark-tight.png#gh-dark-mode-only)

**Build optimized energy management plans for your home automation**

[AEOZ](https://github.com/b0661/AEOZ) provides an adaptable Energy Optimization System (**EOS**). It
is a comprehensive solution for simulating and optimizing home energy systems powered by renewables.
Fine-tune your photovoltaic systems, battery storage, load management, and electric vehicles, all
while factoring in real-time electricity pricing.

**AEOZ** builds upon and extends the principles of
[Akkudoktor-EOS](https://github.com/Akkudoktor-EOS).

You can install and use **AEOZ** alongside Akkudoktor-EOS without any interference.

## Why choose AEOZ?

**AEOZ** empowers you to create optimized energy management plans tailored to your unique setup,
including PV systems, batteries, electric vehicles, household loads, and electricity pricing.
Seamlessly integrate **AEOZ** with popular home automation systems like NodeRED, Home Assistant,
and EVCC.

While largely feature-equivalent to Akkudoktor-EOS, **AEOZ** offers enhancements.

- The GENETIC0 and GENETIC optimizers are still at your disposal besides OHMRAKEL42.
- Easy integration of more optimizers (AI skills and ADRs, pluggable optimizer interface).
- An adapter controls local devices directly, without a home automation system:
  - controls SMA Sunny Tripower Smart Energy inverters with battery,
  - monitors SMA Energy Meters and
  - monitors BYD Battery-Box Premium batteries.

Did you know? The name **AEOZ** is inspired by one of the
[mythical horses](https://theequinest.com/horses-of-helios) that, alongside the Greek god
[Helios](https://en.wikipedia.org/wiki/Helios), pulled the Sun Chariot across the sky.

## Contributions

Here are some ways to get involved:

- [GitHub Issue Tracker](https://github.com/b0661/AEOZ/issues): discuss ideas and features, ask
  for support and report bugs.

## Why not use AEOZ?

The EOS provides only minimal control of your home automation assets: its Control adapter drives
a few devices directly. Other assets require the EOS to be integrated into a home automation
system. If you do not use a home automation system or you feel uncomfortable with the
configuration effort needed for the integration you should better use other solutions.

## Quick Start

### Start with Docker

Run the AEOZ application with Docker (access dashboard at `http://localhost:8604`):

```bash
docker run -d \
  --name aeoz \
  -p 8603:8603 \
  -p 8604:8604 \
  -e OPENBLAS_NUM_THREADS=1 \
  -e OMP_NUM_THREADS=1 \
  -e MKL_NUM_THREADS=1 \
  -e AEOZ_SERVER__AEOZ__HOST=0.0.0.0 \
  -e AEOZ_SERVER__AEOZDASH__HOST=0.0.0.0 \
  -e AEOZ_SERVER__AEOZDASH__PORT=8604 \
  --ulimit nproc=65535:65535 \
  --ulimit nofile=65535:65535 \
  --security-opt seccomp=unconfined \
  b0661/aeoz:latest
```

## System Requirements

- **Python**: 3.11.5 or higher
- **Architecture**: amd64, aarch64 (armv8)
- **OS**: Linux, Windows, macOS

> **Note**: Other architectures (armv6, armv7) require manual compilation of dependencies with Rust and GCC.

## Installation

### Home Assistant add-on

![Supports aarch64 Architecture][aarch64-shield]
![Supports amd64 Architecture][amd64-shield]

[aarch64-shield]: https://img.shields.io/badge/aarch64-yes-green.svg
[amd64-shield]: https://img.shields.io/badge/amd64-yes-green.svg

To install the **AEOZ** add-on in Home Assistant:

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fb0661%2FAEOZ)

1. **Add the repository URL**:

   In Home Assistant, go to:

   ```
   Settings → Add-ons → Add-on Store → ⋮ (top-right menu) → Repositories
   ```

   and enter the URL of this Git repository:

   ```
   https://github.com/b0661/AEOZ
   ```

2. **Install the add-on**:

   After adding the repository, the add-on will appear in the Add-on Store. Click **Install**.

3. **Start the add-on**:

   Once installed, click **Start** in the add-on panel.

4. **Access the dashboard**:

   Click **Open Web UI** in the add-on panel.

5. **Configure AEOZ**:
   In the dashboard, go to **Setup** for the first configuration step by step, or to **Config**
   for all settings.

### Docker (Recommended)

1. **create docker compose file**:

```yaml
services:
  eos:
    image: b0661/aeoz:latest
    container_name: aeoz
    restart: unless-stopped
    env_file:
      - .env  # holds AEOZ_SERVER__AEOZDASH_SESSKEY, see step 2
    environment:
      - OPENBLAS_NUM_THREADS=1
      - OMP_NUM_THREADS=1
      - MKL_NUM_THREADS=1
      - AEOZ_SERVER__AEOZ__HOST=0.0.0.0
      - AEOZ_SERVER__AEOZ__PORT=8603
      - AEOZ_SERVER__AEOZDASH__HOST=0.0.0.0
      - AEOZ_SERVER__AEOZDASH__PORT=8604
    ports:
      - "8603:8603"   # EOS API
      - "8604:8604"   # AEOZdash
    volumes:
      - ./data:/data
```

2. **create a .env file with the secret**:

```bash
echo "AEOZ_SERVER__AEOZDASH_SESSKEY=$(openssl rand -hex 32)" > .env
```

3. **pull image and start**:

```bash
docker pull b0661/aeoz:latest
docker compose up -d
```

4. **Access the AEOZ application**:

   - API: http://localhost:8603
   - API docs: http://localhost:8603/docs
   - AEOZdash: http://localhost:8604

Configuration and data are stored in `./data`.

> **Note:** The `docker-compose.yaml` in the repository root is intended for development
> (it builds the image locally and relies on the repository's `.env`). Use the file above
> if you only want to run the published image.

### From Source

#### Install uv (one-time setup)

**Windows**

```bash
irm https://astral.sh/uv/install.ps1 | iex
```

**Linux**

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

#### Clone the Repository

```bash
git clone https://github.com/b0661/AEOZ.git
cd AEOZ
```

#### Create a Virtual Environment and install dependencies

```bash
uv sync --extra dev
```

#### Run the AEOZ application

```bash
uv run python -m aeoz.applications.aeoz.main
```

## Configuration

The AEOZ application uses `EOS.config.json` for configuration. If the file doesn't exist, a default configuration
is created automatically.

### Custom Configuration Directory

```bash
export AEOZ_DIR=/path/to/your/config
```

### Configuration Methods

1. **AEOZdash** (Recommended) - Web interface at `http://localhost:8604`, with a setup assistant
   for the first configuration (menu **Setup**)
2. **Manual** - Edit `EOS.config.json` directly
3. **API** - Use the [Server API](https://petstore3.swagger.io/?url=https://raw.githubusercontent.com/b0661/AEOZ/refs/heads/main/openapi.json)

See the [documentation](https://aeoz.readthedocs.io/) for all configuration options.

## Port Configuration

**Default ports**: 8603 (API), 8604 (Dashboard)

If running on shared systems (e.g., Synology NAS), these ports may conflict with system services.
Reconfigure port mappings as needed:

```bash
docker run -p 8605:8603 -p 8606:8604 ...
```

## API Documentation

Interactive API docs available at:
- Swagger UI: `http://localhost:8603/docs`
- OpenAPI Spec: [View Online](https://petstore3.swagger.io/?url=https://raw.githubusercontent.com/b0661/AEOZ/refs/heads/main/openapi.json)

## Resources

- [Full Documentation](https://aeoz.readthedocs.io/en/latest/)

## Contributing

We welcome contributions! See [CONTRIBUTING](CONTRIBUTING.md) for guidelines.

[![Contributors](https://contrib.rocks/image?repo=b0661/AEOZ)](https://github.com/b0661/AEOZ/graphs/contributors)

## License

This project is licensed under the Apache License 2.0 - see the LICENSE file for details.
