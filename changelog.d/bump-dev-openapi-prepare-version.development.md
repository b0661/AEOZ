`make prepare-version` on a development version leaves `.env`, `config.yaml` and `VERSION_DATE` at
the released version and only regenerates the documentation: they name the published Docker image,
the Home Assistant add-on version and the release date.
