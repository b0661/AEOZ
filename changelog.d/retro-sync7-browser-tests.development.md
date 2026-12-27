**Browser tests in `make test-ci`.** `make test-ci` also runs the AEOZdash browser tests, like the
`test-checks` job of CI, so a green local run means a green CI run. When Chromium lacks system
libraries, a browser test says how to install them, and that the image of the AI sandbox
(`ai/Dockerfile`) must provide them.
